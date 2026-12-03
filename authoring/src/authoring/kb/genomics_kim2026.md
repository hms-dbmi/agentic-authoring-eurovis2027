# Genomics Visualization Design Rules

Rules follow: "When/if {Context}, {Approach}, because {Problem}, for {Purpose}."
Organized by the eight dimensions of a good visualization: data, query, encoding, layout and
composition, styling and clarity, axes and legends, interaction, and additions. These are defaults
for when the query is silent: a clear request in the query overrides any of them; a vague or partial
description does not.

Source tags: *(inspection)* by inspection from genomics visualization experts; *(synthesized)*
synthesized from the design knowledge features of Kim, L'Yi, Gehlenborg and Heer, "Automatic Synthesis
of Visualization Design Knowledge Bases" (CHI 2026); *(corpus)* inferred from those features over a
spec corpus.

---

## Data

The right datasets, fields, transforms and regions.

No rules here.

---

## Query

Doing what the query asks, and reading it as written.

No rules here.

---

## Encoding

Marks and channels that fit the data.

1. When displaying a quantitative signal (bigwig, vector), use a bar chart by default; area or line are fine, and rect with colour (heatmap) suits short tracks with many samples, because position along y is read most accurately, for perceptual accuracy. *(inspection)*
2. When displaying several samples of a multivec, give each sample its own row (`row` on the sample field) with bars by default; use area or line for sequential data, rect with colour (heatmap) for dense comparisons, and stacked bars or areas only when part-to-whole matters; do not overlay lines or points of several samples in one row, because colour alone does not separate overlapping lines while rows keep samples apart and values keep position, for accurate per-sample comparison. *(inspection; corpus)*
3. When displaying structural variants with a `withinLink` mark, use `style.linkStyle: "elliptical"` by default, because elliptical arcs make breakpoint positions easier to read with less clutter, for readable SV events. *(inspection)*
4. When displaying a nucleotide sequence, use semantic zoom: aggregate base composition when zoomed out and nucleotide letters when zoomed in; use separate rows per base only when per-base comparison is the task, because what can be read changes with scale, for zoom-appropriate detail. *(inspection)*
5. When displaying BAM data, show coverage as area or bar directly above the reads, because area or bar shows depth as magnitude and the coverage summarises the reads below it, for multi-scale context. *(inspection)* Do not flip the reads track, because `displace` stacks reads downward, for consistent orientation. *(synthesized)*
6. When a track uses both x and y as genomic axes (a contact matrix), put at most one such track in a view, because it uses both positional axes, for avoiding encoding conflicts. *(synthesized)*

---

## Layout and Composition

How views and tracks are arranged and sized.

1. When adding context tracks (cytoband, gene annotation), place them first, at the top, because readers scan top to bottom and expect context first, for a natural reading flow. *(synthesized)*
2. When organizing several tracks, group them by file type, because similar encodings sitting together are easier to compare, for reduced cognitive load. *(inspection)*
3. When showing different loci, place them side by side (`arrangement: "horizontal"`), because stacking views vertically suggests the same locus, so different loci stacked can be read as one region, for unambiguous locus identity. *(inspection)*
4. When using a circular layout, show the whole genome or whole chromosomes, not small regions, because a small region on a circle draws as a partial, misleading arc, for correct spatial representation. *(corpus)*
5. When several views show the same data type, use the same chart type, because a change of chart type reads as a meaningful difference, for visual consistency. *(corpus)*

---

## Styling and Clarity

Colour and labelling that let the visualization be read.

1. When several views colour the same variable, keep one colour per sample or category in every view and declare `domain` and `range`, because a category in a different colour reads as a different thing, for visual consistency. *(inspection)*
2. When colour encodes a nominal field, use at most about 6 categories and switch to rows beyond that, because more hues are hard to tell apart, for perceptual discriminability. *(corpus)*
3. When overlaying tracks, give the overlaid marks an opacity around 0.5–0.7, because otherwise lower layers are hidden, for visibility of every layer. *(corpus)*

---

## Axes and Legends

The references a reader needs to decode positions, values and colours.

No rules here.

---

## Interaction

Linking, navigation, tooltips and zoom-dependent detail.

1. When views show the same region, share a `linkingId` on the x channel (or on the view), because matching domains alone do not synchronise zoom and pan, for coordinated navigation. *(synthesized)*
2. When text marks span intervals (gene names, band labels, letters), add a `visibility` condition, because intervals drawn at every zoom level overplot when zoomed out, for zoom-appropriate detail. *(synthesized)*

---

## Additions

What to add beyond the request, and how.

No rules here.
