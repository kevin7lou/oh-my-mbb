---
schema_version: oh-my-mbb.extension.v1
extension_kind: methodology-card
id: channel-mix
title: Channel mix and revenue changes
version: 1.0.0
tags: [revenue, channel, mix, bridge, share]
methodology_spec:
  triggers:
    - A change in sales share is being used to explain a change in revenue.
  anti_scenarios:
    - Channels overlap or their definitions have changed between periods.
  decision_jobs:
    - Compare the shift in share with the change in absolute revenue.
  recommended_visuals: [A5, B1]
---

# Channel mix and revenue changes

1. Confirm that each sale belongs to exactly one channel. Use comparable periods and currencies.
2. Multiply each period’s channel shares by its own sales total. Use unrounded shares where possible.
3. Subtract prior sales from current sales for each channel. Reconcile the total change with the company figure and explain rounding differences.
4. Show shares and amounts separately. A channel can lose share while still growing in absolute terms.

In the [sample data](../../examples/channel-mix/mix.json), direct sales go from 30% of $100m to 50% of $120m. That is a gain of 20 percentage points and $30m in one year.
