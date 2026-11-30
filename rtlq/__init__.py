"""rtlq - synthesis-free timing (critical path) estimation for RTL.

Pipeline:  RTL --(Yosys frontend, no cell library)--> word/bit-level netlist
           --> timing graph with technology-parameterised operator delay models
           --> static timing analysis (arrival/required/slack, top-K paths)
           --> optional LLM review (false paths, caveats, optimisation advice)
"""

__version__ = "0.1.0"
