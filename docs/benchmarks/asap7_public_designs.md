# Public designs of the ASAP7 calibration set

| Design | Source | Commit | Top | Clock | Files | Note |
|---|---|---|---|---|---:|---|
| cv32e40p | [openhwgroup/cv32e40p](https://github.com/openhwgroup/cv32e40p) | b353438 | `cv32e40p_core` | `clk_i` | 28 | OpenHW CV32E40P RV32IMC core (FPU off), core only |
| biriscv | [ultraembedded/biriscv](https://github.com/ultraembedded/biriscv) | 6af9c4b | `riscv_core` | `clk_i` | 18 | dual-issue RV32IM core (caches / TCM not included) |
| sha256 | [secworks/sha256](https://github.com/secworks/sha256) | 9242d91 | `sha256` | `clk` | 4 | SHA-256 with register interface |
| sha512 | [secworks/sha512](https://github.com/secworks/sha512) | 24b0489 | `sha512` | `clk` | 5 | SHA-512 with register interface |
| axi_crossbar | [alexforencich/verilog-axi](https://github.com/alexforencich/verilog-axi) | 516bd5d | `axi_crossbar` | `clk` | 8 | AXI4 crossbar, default 4x4, 32-bit |
| wb_conmax | [freecores/wb_conmax](https://github.com/freecores/wb_conmax) | c2597a1 | `wb_conmax_top` | `clk_i` | 9 | OpenCores Wishbone interconnect matrix 8x16 (IWLS 2005) |
| des_perf | [freecores/des](https://github.com/freecores/des) | 6f78655 | `des` | `clk` | 11 | OpenCores DES, performance-optimised (IWLS 2005 des_perf) |
| wb_dma | [freecores/wb_dma](https://github.com/freecores/wb_dma) | 5612633 | `wb_dma_top` | `clk_i` | 13 | OpenCores Wishbone DMA (IWLS 2005) |
| tv80 | [freecores/tv80](https://github.com/freecores/tv80) | be7ff86 | `tv80s` | `clk` | 5 | OpenCores Z80 core |
| aes_inv | [freecores/aes_core](https://github.com/freecores/aes_core) | 0d81d6e | `aes_inv_cipher_top` | `clk` | 6 | OpenCores AES-128 decryption (aes_core) |
| tinyrocket | ORFS designs/src/tinyRocket (chipsalliance/rocket-chip, TinyConfig) | 8d95c46 | `RocketTile` | `clock` | 6 | Rocket core tile (TinyConfig), memories as flip-flops |
