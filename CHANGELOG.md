# Changelog

## 0.1.0

First public release.

* Synthesis-free critical-path estimation: Yosys front-end (Verilog / SystemVerilog via yosys-slang),
  bit-accurate timing graph, ASIC standard-cell operator delay models, STA with top-K paths,
  per-line slack annotation, false / multicycle / disable exceptions, multi-clock domains.
* Two representations (word-level operators and bit-level SOG) combined by a calibrated ensemble.
* Built-in technologies: NanGate45, Sky130 HD (extracted from Liberty), unit FO4; `rtlq techgen`
  for any Liberty library and `rtlq calibrate` for user ground truth.
* LLM layer (Claude): `analyze --llm` review with tool-verified exceptions, `optimize` rewrite loop
  with simulation equivalence check, `context [--with-prompt]` export for any LLM. Prompts live in
  `rtlq/prompts/` and can be overridden with `RTLQ_PROMPTS_DIR`.
* Text, JSON and HTML (slack-coloured source) reports; batch ranking of LLM candidates.
* At most 4 CPUs by default (`--cpus`, `RTLQ_CPUS`); Linux, macOS and Windows installers.
