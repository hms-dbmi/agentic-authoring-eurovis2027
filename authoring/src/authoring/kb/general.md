# General Visualization Design Knowledge Base

Rules follow: "When/if {Context}, {Approach}, because {Problem}, for {Purpose}."
Organized by topic.

---

## Foundational

1. When encoding quantitative data, use linear scales and ensure mark size/length is proportional to data values (e.g., map bubble size to area, not radius), because disproportionate encodings mislead about magnitudes, for graphical integrity.
2. When adding non-data visual elements (gridlines, labels, decorations), include only those that aid comprehension and remove those that clutter, because unnecessary elements waste space while useful reference marks improve reading, for efficient communication.
3. When mapping data to visual channels, ensure the number of distinct values does not exceed the channel's effective resolution (6-8 for color, 4-5 for shape, continuous for position), because exceeding channel capacity makes values indistinguishable, for reliability.
4. When designing any visualization, ensure its core message is readable without interaction, because not all contexts support interaction, for robustness. When adding interactivity, add only what the user's tasks require, for simplicity.

---

## Color

1. When encoding categorical data with color, limit the palette to 6-8 distinct hues; if more categories exist, supplement with patterns, textures, or shapes. Check: flag if color-channel unique values > 10.
2. When selecting a color palette, match the type to the data: qualitative for categorical, sequential for ordered/continuous, diverging for data with a meaningful midpoint, because mismatched palettes misrepresent data structure, for accurate interpretation. Check: flag continuous scheme on categorical field or categorical scheme on ordinal field.
3. When encoding sequential or continuous data, do not use rainbow colormaps; use perceptually uniform alternatives (Viridis, Cividis), because rainbow has perceptual discontinuities and is inaccessible to colorblind viewers, for accurate and accessible reading.
4. When domain conventions for color exist, follow them, because domain-familiar mappings reduce cognitive effort, for immediate understanding.
5. When a visualization relies on color alone to distinguish categories, provide a redundant non-color channel (shape, pattern, label) for accessibility, because ~8% of males have color vision deficiency.
6. When two different fields are encoded with color in the same view, give them visibly different colors, because readers take the same color to mean the same thing, for unambiguous color.
7. When several tracks or views use color for categories, use one color scale for the whole figure: each category one color everywhere and no color reused for another category, so that one legend can explain several tracks, because a figure-wide mapping is learned once, for consistent reading across views.

---

## Chart Type Selection

1. When comparing exact quantities across categories, prefer bar charts over bubble charts, pie charts, or treemaps, because position along a common baseline is the most accurately perceived channel (Cleveland & McGill), for precise comparison.
2. When showing part-to-whole relationships, pie charts are acceptable only when one or two categories clearly dominate and the total is meaningful; when no slice visually dominates or categories exceed 5, prefer a bar chart.
3. When showing trends over time, prefer line or area charts over bar charts, because continuous marks on a time axis make temporal patterns visually salient, for effective trend communication.
4. When a stacked chart makes small categories invisible, use small multiples, logarithmic scales, or normalized (percentage) views, because dominant categories compress smaller ones, for ensuring all categories remain discernible.
5. When a chart type becomes cluttered (many flows in Sankey, many polygons in radar, many leaves in treemap), switch to a simpler alternative or add tooltips for unreadable elements, because clutter prevents reading individual values, for readability.
6. When a line mark is used with a categorical (nominal) axis, change it to a bar mark, because lines imply continuity between unordered categories, for accurate representation.

---

## Encoding

1. When encoding quantitative data, prefer position and length over area, color saturation, or angle, because position and length are the most accurately perceived channels, for precise data reading.
2. When the same field is mapped to multiple channels, remove it from the less effective channel (rank: position > color > size > shape) and reassign to a different variable, unless the redundancy serves accessibility (see Rule 9) or colours categories already separated by position (rows), up to about 6 of them, which readers expect and which keeps each category recognisable across views, because unnecessary redundancy wastes encoding capacity, for information density.
3. When encoding 5+ dimensions in 2D, map two quantitative variables to x/y position and use color, size, shape for the rest, or use parallel coordinates, because a single chart cannot encode all dimensions equally, for multi-dimensional pattern discovery.
4. When a visual channel maps to a field with cardinality of exactly 1, remove that encoding and relocate the constant to the title or subtitle, because a channel producing no variation wastes space, for efficient channel usage.

---

## Scale and Axis

1. When designing a bar or area chart, always include zero in the baseline, because a non-zero baseline exaggerates differences, for graphical integrity. Percentage bar charts need not extend to 100% if the data range is well below that.
2. When outliers dominate the scale, use logarithmic or quantile-based scales, capped scales with annotation, or inset views, because a linear scale compressed by outliers makes the rest indistinguishable; always annotate any scale cap, for detail preservation with transparency.
3. When comparing side-by-side or small-multiple charts of the same region at the same resolution, use the same axis scale across all panels (an overview and its detail are not such panels: they show one signal at different resolutions), because inconsistent scales lead to false visual comparisons, for accurate cross-panel judgment.
4. When comparing across groups of different sizes (e.g., populations, genome lengths), normalize to a common denominator, because raw counts reflect group size more than the phenomenon, for fair comparison.
5. When ordinal data is displayed without respecting its natural order, enable proper sorting, because arbitrary ordering hides progression, for correct communication.
6. When showing nominal categories on a bar chart (a categorical axis, not a genomic one), sort bars by the quantitative value (descending) unless a natural order exists, because arbitrary order makes ranking harder, for efficient comparison.
7. When a bar chart has many nominal categories or long labels (not genomic positions), transpose to horizontal orientation, because vertical labels require rotation and are hard to read, for legibility.

---

## Labels and Annotations

1. When a chart has significant events, thresholds, or data gaps, annotate them directly, because viewers cannot infer context from data alone, for guiding interpretation.
2. When labels or annotations overlap, resolve with rotation, staggering, filtering to every Nth label, tooltips, or leader lines, because overlapping text is unreadable, for legibility.
3. When a non-positional channel (color, size, shape) encodes data, ensure its legend is enabled, prominent, and positioned close to the data, because without a legible legend the viewer cannot decode the channel, for interpretability.
4. When a chart title does not match the actual encodings, aggregations, or fields, regenerate it from the spec (e.g., "Sum of Sales by Category"), because misleading titles cause wrong conclusions, for accurate interpretation.
5. When a track or series shows a single category in one color, name it directly in its title instead of a legend, because a one-entry legend only repeats the title, for direct labelling.
6. When writing a title or subtitle, say what is shown (the data, samples, region, build, or a limitation of them), not how to operate the visualization (drag the brush, zoom, hover for values), because a reader finds the interactions in the interface while the data cannot be identified from anywhere else, for interpretability.

---

## Marks and Perception

1. When size encoding is used, prefer circles or squares (symmetric shapes), because area perception is most reliable for regular shapes, for consistent size comparison.
2. When marks are too small to perceive (< 3px in smallest dimension), or when fewer than 10 marks occupy a large canvas, increase mark size or reduce chart dimensions, because imperceptible marks render the chart blank, for visual presence.
3. When marks are heavily overplotted, apply jittering (categorical axes), convert to heatmap (quantitative axes), reduce opacity, or use log/power scales for skewed data, because overplotting hides density information, for revealing data distribution.
4. When a histogram exceeds 20 bins, reduce to 10-20, because too many bins create noise obscuring the distribution shape, for pattern visibility. When bin boundaries are non-"nice" (e.g., 3.7), enable nice binning.
5. When layered histograms use inconsistent binning parameters, unify bin configuration across all layers, because misaligned bins make comparison impossible, for meaningful overlay.
6. When text annotations lack contrast, increase font size (min 10px annotations, 12px axis labels), add a halo/stroke, or adjust color, because low-contrast or small text is unreadable, for legibility.
7. When every axis of a view is hidden, show one, because without ticks the reader cannot extract positions or values, for basic readability. An axis shared by several charts on the same scale needs showing only once: the x-axis for charts stacked vertically, the y-axis for charts side by side.
8. When applying aggregation, ensure the function matches the field type (sum/mean for quantitative, count/distinct for categorical); do not sum percentages or average identifiers, because invalid transforms produce meaningless results, for data integrity.

---

## Multi-View and Interaction

1. When designing a multi-view dashboard, evaluate views against five criteria: (a) Specificity: each view addresses the user's stated interest; (b) Interestingness: prefer fields with high variance, outliers, or correlations over flat distributions; (c) Diversity: views differ in data, encoding, or transformation; (d) Coverage: the dashboard spans a broad proportion of available attributes; (e) Parsimony: use the fewest views necessary. The first four favor more views; parsimony counterbalances them. Balance based on the user's query scope.
2. When composing multiple views that share a data dimension, link them via coordinated interaction (brushing, synchronized zoom/pan, filtering), because unlinked views force mental cross-referencing, for integrated analysis.
3. When combining multiple charts, ensure consistent visual language: shared color-to-category mappings, coordinated legends, and same scales for comparable axes, because inconsistency forces viewers to re-map encodings, for seamless cross-view reading.
4. When designing interaction flow, follow the Visual Information-Seeking Mantra: overview first, zoom and filter, then details on demand, for intuitive exploration. For domain experts, also support a "details first" entry point.
5. When a static visualization would be cluttered showing all data at once, add interactive filtering, tooltips, and drill-down, because interactivity lets users control complexity without sacrificing completeness, for balancing overview and detail.
6. When the x-axis encodes a long sequential domain (e.g., genomic coordinates, time series), use a wide aspect ratio (at least 3:1); when encoding a matrix (e.g., contact map), use a square aspect ratio, because inappropriate aspect ratios distort feature prominence, for truthful perception.

---

## Data Edge Cases

1. When outliers are present, do not clip or remove them by default; show them and annotate if necessary, because outliers may represent the most important findings, for data integrity.
2. When presenting data with known limitations or missing values, disclose them explicitly and represent gaps visually (break in line, distinct mark, gray fill) rather than silently omitting, because undisclosed omissions bias interpretation, for transparency.
3. When a view may render with zero data points after filtering, display an explicit empty-state message rather than a blank canvas, because a blank view is ambiguous (no data vs. loading vs. error), for clarity.

