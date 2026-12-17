# Labels (lane 3)

Label files for evaluation, and notes on what each label means. **Only `src/logpulse/evaluate.py` may read this folder** (CLAUDE.md §8 rule 5): never use labels as features, in prompts or to pick thresholds on data we report results on.

For each dataset, write: source (URL), what is labelled (line, window, session, instance), how many positives, and the known failure scenario (onset time, affected component).
