"""DREAMPlace driver: global + detailed placement, then RUDY / pin-density congestion maps.

Runs inside the DREAMPlace virtualenv (torch + compiled DREAMPlace ops), as a separate
process started by rtlphys.physical:

    <venv>/bin/python dp_driver.py job.json

job.json keys:
  dreamplace_root  install dir that contains the `dreamplace` package
  lefs, def_in, result_dir, design, threads, target_density, iterations,
  legalize, detailed, route_bins, h_cap_per_um, v_cap_per_um, dbu_per_um,
  ignore_nets (list of net names left out of RUDY, e.g. clocks), seed
Writes <result_dir>/placed.def and <result_dir>/congestion.json.
"""
import json
import os
import sys
import time


def main(job_path):
    job = json.load(open(job_path))
    sys.path.insert(0, job["dreamplace_root"])
    sys.path.insert(0, os.path.join(job["dreamplace_root"], "dreamplace"))
    threads = int(job.get("threads", 4))
    os.environ["OMP_NUM_THREADS"] = str(threads)

    import logging
    import numpy as np
    import torch
    torch.set_num_threads(threads)
    logging.root.name = "DREAMPlace"
    logging.basicConfig(level=logging.INFO, format="[%(levelname)-7s] %(name)s - %(message)s",
                        stream=sys.stdout)

    import Params
    import PlaceDB
    import NonLinearPlace
    from dreamplace.ops.rudy import rudy_cpp
    from dreamplace.ops.pin_utilization import pin_utilization

    params = Params.Params()          # defaults come from dreamplace/params.json
    cfg = {
        "lef_input": job["lefs"],
        "def_input": job["def_in"],
        "verilog_input": "",
        "gpu": 0,
        "num_threads": threads,
        "result_dir": job["result_dir"],
        "target_density": float(job["target_density"]),
        "density_weight": 8e-5,
        "random_seed": int(job.get("seed", 1000)),
        "random_center_init_flag": 1,
        "deterministic_flag": 1,
        "dtype": "float32",
        "enable_fillers": 1,
        "stop_overflow": float(job.get("stop_overflow", 0.07)),
        "legalize_flag": int(job.get("legalize", 1)),
        "detailed_place_flag": int(job.get("detailed", 1)),
        "routability_opt_flag": 0,
        "timing_opt_flag": 0,
        "plot_flag": 0,
        "ignore_net_degree": int(job.get("ignore_net_degree", 100)),
        "global_place_stages": [{
            "num_bins_x": 0, "num_bins_y": 0,
            "iteration": int(job.get("iterations", 1000)),
            "learning_rate": 0.01,
            "wirelength": "weighted_average",
            "optimizer": "nesterov",
            "Llambda_density_weight_iteration": 1,
            "Lsub_iteration": 1,
        }],
        "route_num_bins_x": int(job["route_bins"][0]),
        "route_num_bins_y": int(job["route_bins"][1]),
        "unit_horizontal_capacity": 1.0,
        "unit_vertical_capacity": 1.0,
        "unit_pin_capacity": float(job.get("unit_pin_capacity", 0.058)),
        "pin_stretch_ratio": 1.414213562,
        "sort_nets_by_degree": 0,
        "solution_file_suffix": "def",
    }
    params.fromJson(cfg)

    t0 = time.time()
    placedb = PlaceDB.PlaceDB()
    placedb(params)
    t_read = time.time() - t0

    t1 = time.time()
    placer = NonLinearPlace.NonLinearPlace(params, placedb, None)
    metrics = placer(params, placedb, 0.01)
    t_place = time.time() - t1

    os.makedirs(job["result_dir"], exist_ok=True)
    out_def = os.path.join(job["result_dir"], "placed.def")
    placedb.write(params, out_def)

    # ---------------------------------------------------------------- congestion
    # positions in DREAMPlace's scaled frame; capacities converted to the same frame
    pos = placer.pos[0].data.clone().cpu()
    pin_pos = placer.op_collections.pin_pos_op(pos)
    dc = placer.data_collections
    scale = float(getattr(params, "scale_factor", 1.0) or 1.0)
    shift = getattr(params, "shift_factor", [0.0, 0.0]) or [0.0, 0.0]
    dbu = float(job["dbu_per_um"])
    # tracks per scaled unit of length
    h_cap = float(job["h_cap_per_um"]) / dbu / scale
    v_cap = float(job["v_cap_per_um"]) / dbu / scale
    nbx, nby = int(job["route_bins"][0]), int(job["route_bins"][1])
    xl, yl, xh, yh = placedb.xl, placedb.yl, placedb.xh, placedb.yh
    bsx, bsy = (xh - xl) / nbx, (yh - yl) / nby

    # RUDY: skip clock nets (routed separately) and very high fanout nets
    weights = dc.net_weights.clone().cpu()
    ignore = set(job.get("ignore_nets", []))
    name2id = placedb.net_name2id_map
    for n in ignore:
        if n in name2id:
            weights[name2id[n]] = 0
    starts = dc.flat_net2pin_start_map.cpu()
    deg = starts[1:] - starts[:-1]
    weights[deg > int(job.get("ignore_net_degree", 100))] = 0

    hmap = torch.zeros((nbx, nby), dtype=pin_pos.dtype)
    vmap = torch.zeros_like(hmap)
    rudy_cpp.forward(pin_pos, starts, dc.flat_net2pin_map.cpu(), weights,
                     bsx, bsy, xl, yl, xh, yh, nbx, nby, 1, hmap, vmap)
    area = bsx * bsy
    hmap.mul_(1.0 / (area * h_cap))
    vmap.mul_(1.0 / (area * v_cap))

    pin_op = pin_utilization.PinUtilization(
        pin_weights=dc.pin_weights, flat_node2pin_start_map=dc.flat_node2pin_start_map,
        node_size_x=dc.node_size_x, node_size_y=dc.node_size_y,
        xl=xl, yl=yl, xh=xh, yh=yh,
        num_movable_nodes=placedb.num_movable_nodes, num_filler_nodes=placedb.num_filler_nodes,
        num_bins_x=nbx, num_bins_y=nby,
        unit_pin_capacity=dc.unit_pin_capacity,
        pin_stretch_ratio=params.pin_stretch_ratio, deterministic_flag=1)
    try:
        pmap = pin_op(pos)
    except Exception as e:  # pin map is advisory
        logging.warning("pin utilization failed: %s", e)
        pmap = torch.zeros_like(hmap)

    def um(v, axis):
        return (v / scale + shift[axis]) / dbu

    hpwl = float(metrics[-1].hpwl) if metrics and getattr(metrics[-1], "hpwl", None) is not None else None
    res = {
        "bins": [nbx, nby],
        "die_um": [um(xl, 0), um(yl, 1), um(xh, 0), um(yh, 1)],
        "h_util": hmap.numpy().round(4).tolist(),     # [x][y]
        "v_util": vmap.numpy().round(4).tolist(),
        "pin_util": pmap.detach().numpy().round(4).tolist(),
        "hpwl_um": (hpwl / scale / dbu) if hpwl is not None else None,
        "t_read_s": round(t_read, 3),
        "t_place_s": round(t_place, 3),
        "num_movable": int(placedb.num_movable_nodes),
        "num_nets": int(placedb.num_nets),
    }
    with open(os.path.join(job["result_dir"], "congestion.json"), "w") as f:
        json.dump(res, f)
    print(f"@@DP done read={t_read:.2f}s place={t_place:.2f}s def={out_def}")


if __name__ == "__main__":
    main(sys.argv[1])
