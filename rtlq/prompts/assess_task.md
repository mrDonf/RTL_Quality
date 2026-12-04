Assess the design as described above:

1. Read `facts.json`, then `report.txt` and `paths.md`.
2. For the worst paths (at least the first three distinct structures), open their `file:line`
   locations in `rtl/` and read the surrounding logic, as in section 5 of the guide.
3. Check how wide the critical region is (`critical_paths.txt`, `facts.json` → `spread`).
4. Go through `suggestions.json`: keep the hints the RTL confirms, refine them, drop the others.
5. Decide the rating and write the answer.

The answer has these parts:

* `summary`: 3 to 6 sentences: what the design does, whether it is good for its clock target, the main
  reason, and the most valuable change.
* `rating` and `rating_reason`: section 9 of the guide; the reason cites the timing status and the
  structures you found.
* `strengths`: what is already done well (short items; may be empty).
* `bottleneck_analysis`: why the critical region is slow, in terms of the RTL (which operators in
  series, which line, outlier or wall).
* `improvements`: at most @MAX_IMPROVEMENTS@, ordered by `priority` (1 = do first). Each one: the
  `path_id` it shortens, the `location` (`file:line` or `file:first-last`), the `problem` in the
  RTL, the `technique`, the `change` in words, the `expected_improvement_pct` of that path, whether it
  `changes_latency`, the `risk` (what else must change or be verified), and an `rtl_sketch` with a
  minimal before / after of only the lines that change.
* `paths`: a verdict for each path of `paths.md` (`real`, `false_path`, `multicycle`, `uncertain`), with
  `from_signal` / `to_signal` exactly as the startpoint and endpoint names of that path,
  `multicycle_cycles` (0 unless multicycle), a `confidence` between 0 and 1 and the RTL lines that
  justify it in `reason`.
* `model_caveats`: where the estimate is likely too high or too low for this design, with a direction
  and a magnitude in percent (may be empty).
* `quality_issues`: implementation-relevant RTL issues (latches, loops, reset style, width
  truncation, unreachable code, simulation / synthesis mismatches), each with a severity and a
  location (may be empty).
* `next_steps`: what the designer should do after reading this (short items).

Write every prose field (`summary`, `rating_reason`, `strengths`, `bottleneck_analysis`, `problem`,
`change`, `risk`, `reason`, `issue`, `next_steps`) in @LANGUAGE@. Keep signal names, file names,
code and the enum values exactly as they are.

Reply with one JSON object that validates against `answer_schema.json` and nothing else.
