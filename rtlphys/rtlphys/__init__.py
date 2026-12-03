"""rtlphys: physically aware RTL timing and congestion estimation.

Pseudo netlist (Yosys, no logic optimisation) -> auto floorplan (OpenROAD) ->
DREAMPlace placement + RUDY congestion -> repair_design -> OpenSTA with placement parasitics.
"""
__version__ = "0.1.0"
