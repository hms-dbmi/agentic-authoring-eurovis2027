# Gosling Conventions for Genomics Visualization

Rules follow the same form, organized by the eight dimensions of a good visualization: data, query,
encoding, layout and composition, styling and clarity, axes and legends, interaction, and additions.
They add to the design rules above and, like them, give way to a clear request in the query.

---

## Data

The right datasets, fields, transforms and regions.

1. When referencing a dataset, use its URL and field names exactly as the catalog gives them, because an empty track usually means a field that does not exist in the dataset, for a track that renders.
2. When the data is hg38, do not declare `assembly`, and when the catalog gives the dataset a different assembly, declare exactly that value, because Gosling defaults to hg38 and any other value draws the data at the wrong coordinates, for correct positions.
3. When using multivec data, list `categories`: Gosling draws only the first N rows of the file and names them in that order (it cannot pick a sample by name; without `categories` every row is drawn, crowded into the track), and leave `binSize` unset unless the query asks for coarser bins, because each step of `binSize` merges bins into fewer marks, so lines break at tile edges and bars thin out, for full resolution.
4. When drawing gene annotation from beddb, include `exonIntervalFields` and draw exons with a `filter` on `type == "exon"` followed by `exonSplit`, because without them there are no exon rows to draw, for complete gene structures.
5. When drawing links (structural variants, BEDPE), give both endpoints a start and end field (`start1`/`end1`, `start2`/`end2`) listed in `genomicFields` / `genomicFieldsToConvert`, because a swapped or missing field produces empty or broken arcs, for correct links.
6. When showing BAM data, produce two tracks, a coverage track (`coverage` transform) and a reads track (`displace` transform), because one alone shows either depth or reads but not both, for a complete alignment view.
7. When the data needs reshaping, use `filter` to keep certain categories, `log` (with `base`) when a signal spans orders of magnitude, `svType` to classify SV arcs from strand fields, `genomicLength` when interval length is a visual channel, `subjson` for nested JSON fields, and `concat` / `replace` for label strings, because Gosling encodes only fields that exist after the transforms, for encodings that match the question.
8. When loading CSV or TSV data with chromosome names, leave `chromosomePrefix` unset unless the file names chromosomes with a prefix other than `chr` (such as `hs1`), because Gosling already reads `chr1` and bare numbers like `1`, and a prefix the file does not use matches no rows (a file with `1` and `chromosomePrefix: "chr"` loads nothing), for a track that renders.
9. When the requested datasets are on different assemblies (hg38 and hg19, say), keep each on its own: declare `assembly` on the track or view whose data is not hg38, do not convert coordinates (no liftover) and do not ask the user about it, and say in a subtitle that the builds differ, because Gosling can only load the hosted files as they are, so a converted copy cannot be shown, for the requested data as given.
10. When loading CSV, BED or other row data with many rows, keep Gosling's `sampleLength` (1000) or raise it only while the marks stay readable (well under 10,000 links or points), say in a subtitle that the track shows a random sample, and use a `filter` to narrow the data rather than a larger sample, because Gosling draws a uniform random sample of at most `sampleLength` rows per tile in view (filters apply first, and zooming in shows more), while tens of thousands of arcs or points overplot into a solid shape, hide their colours and render slowly, for readable marks.

---

## Query

Doing what the query asks, and reading it as written.

1. When the query states a requirement (a dataset, sample, region, mark, colour or arrangement), follow it even where it departs from a convention, because the request is what the user asked for, for compliance with the query.
2. When the query names a dataset, sample or region, show exactly that one, not a similar substitute, because a substitute answers a different question, for compliance with the query.
3. When the query's wording is vague or partial, keep the conventions, because vague wording does not express a different intent, for sound defaults.
4. When the query asks for a static visualization, leave out navigation (zooming, panning, brushing) but keep the other elements, because "static" concerns navigation, not readability, for compliance with the query.
5. When more than one catalog dataset fits the query (the same mark or assay from different sources), treat the choice as open: ask which one when a user is available, otherwise take the one whose name and tags match the query most closely, because the datasets differ in samples and values, so a silent pick can show a different signal than the user meant, for the intended data.

---

## Encoding

Marks and channels that fit the data.

1. When displaying gene annotation, use one overlaid track with rows by strand (`row: {field: "strand", domain: ["+", "-"]}`), coloured by strand. The full form (default) has `rule` for the gene body, `triangleRight` / `triangleLeft` for strand, `rect` for exons and `text` for the gene name; the compact form, when the query asks for minimal annotation, has `triangleRight` at `end` for `+` and `triangleLeft` at `start` for `-`. Put the visibility condition on the `text` layer: `{"operation": "less-than", "measure": "width", "threshold": "|xe-x|", "transitionPadding": 10, "target": "mark"}`, because gene names overplot when zoomed out while bodies and exons should stay visible, for a readable annotation at every zoom level.
2. When displaying a cytoband ideogram, draw a `rect` per band in Giemsa colours (gneg white; gpos25/50/75/100 grey to black; acen red; gvar light blue; stalk lighter blue), centromeres as `triangleLeft` for `acen-1` and `triangleRight` for `acen-2` meeting at the centromere, and give band labels a visibility condition, because readers know this idiom and its colours, for immediate recognition.
3. When displaying structural variants, use `withinLink` (both ends in one view) or `betweenLink` (ends in two views), never bar height or rect unless asked, with `x`/`xe` for one endpoint and `x1`/`x1e` for the other, because the default and `circular` link styles let long arcs run off the track, for readable SV events. To colour links by a field (SV type, say), put the same mapping on both `stroke` and `color`, with `legend: true` on `color`, because a link's breakpoint intervals are too narrow for its fill to show, so its outline is what is seen and it is black unless `stroke` is set, while Gosling builds the legend from `color` only, for links in the colours their legend names.
4. When a nucleotide sequence is zoomed in between composition and letters, draw a coloured `rect` (or bar) per base in nucleotide colours, and show letters as `text` only at base-pair zoom, because letters need base-pair room, for zoom-appropriate detail.
5. When displaying BAM reads, draw them as `rect` in rows, because each read is an interval, for a readable pileup.
6. When displaying a contact matrix, use `rect` with x and y both genomic, `width` equal to `height` and `style.matrixExtent: "full"`, because a non-square matrix distorts distances, for a truthful 2D view.
7. When choosing a mark for other data, use point for sparse events (mutations), rect for intervals, and line or area for continuous signals, because each mark matches how the data is distributed along the genome, for appropriate encoding.
8. When colour encodes data, use sequential schemes for ordered values, diverging only when the data has a real midpoint, and categorical only for categories, because a scale's structure is a claim about the data, for accurate interpretation.
9. When encoding a quantitative signal on y, leave `y.domain` unset unless the query asks for a fixed range, because finer zoom levels average over smaller bins, so peaks grow as you zoom in (for an H3K27ac multivec: 0.0026 at 512 kb bins, 0.0048 at 32 kb) and a fixed domain clips them, while Gosling rescales y to what each view draws, for readable signal at every zoom level.

---

## Layout and Composition

How views and tracks are arranged and sized.

1. When showing a linear overview and its detail, stack them in one column, the detail below or above the overview, and put several details of one overview side by side in one row below or above it, because a view to the right of another reads as further along the genome (see the rule on different loci), for an unambiguous overview and detail.
2. When placing context tracks, the bottom is fine too, but never put them between data tracks, because they would split the data apart, for a natural reading flow.
3. When sizing views, leave the width to Gosling's default (600) unless the query asks for a size, and when a view does get a width, give every view composed with it the same one, because Gosling draws a view without a width at 600 and matched widths let readers map positions between views, for easy cross-view reading.
4. When sizing tracks, keep context tracks short, data tracks taller, and equivalent tracks the same height, because unequal heights suggest unequal importance, for balanced proportions.
5. When tracks share a genomic axis, keep them in one view rather than separate ones, because one view keeps them aligned and navigated together, for reduced cognitive load.

---

## Styling and Clarity

Colour and labelling that let the visualization be read.

1. When choosing colours, use the Gosling default palette unless the query names colours, the data has an established palette (cytoband stains, nucleotides), or another field in the same view already uses the default palette (then set a `range` for this one, see general Color rule 6), because the default is a sound choice and a convention is already known to readers, for familiar, consistent colour.
2. When one colour scale spans the figure (general Color rule 7), a track drawn in one constant colour (copy-number gain, LOH), or another field's categories, can join it: add the names and colours to the `domain` and `range` of the track that shows the legend, so that legend also explains them (Gosling lists every `domain` entry, drawn or not), because one legend then explains several tracks, for consistent reading.
3. When applying opacity to overlaid marks, apply it only where marks of the same kind hide each other (several areas or lines in one row), not to idiom layers (gene annotation, cytoband, brush), because those layers are drawn to be seen whole, for clear idioms.
4. When titling, make sure a reader can tell what each part shows, from its own title or from an overall title that covers it; an overall title is enough when the parts show the same data, not when they show different data, because an unidentified part cannot be interpreted, for interpretability. Gosling draws only the root `title` and `subtitle` and each track's `title` (a view's `title` shows only as the title of its tracks that have none); view and track subtitles are not drawn, and the root subtitle is one line cut off at the visualization's width, so keep it short and put what a reader must see in the title or a track title.

---

## Axes and Legends

The references a reader needs to decode positions, values and colours.

1. When tracks share a genomic axis, show one axis per group of aligned tracks, on the top or bottom, hide the others with `axis: "none"`, and never hide every axis of a view, because one axis is enough for aligned tracks and none leaves no positional reference, for readable positions without clutter.
2. When a track shows quantitative values on y, show its y-axis (one per overlay is enough), except for sequence bars; a tooltip can add exact values but does not replace the axis, because the values should be readable without interaction, for readable values. In a circular view put the y-axis on the `left`: Gosling draws a `right` one as a slanted outlined frame in the gap.
3. When a nominal colour channel has more than one category, set `legend: true`, unless the colours are cytoband stains or the categories are already labelled by rows with their labels shown (`row` with `legend: true`; rows are unlabelled by default) or by text, because without a key the colours cannot be decoded, for interpretability. In a circular view of stacked tracks Gosling draws only the legend of the first (outermost) track, so a legend declared on an inner track, such as SV arcs, which belong inside, is not shown: keep the arcs inside; if the same field is also drawn in a linear view, set `legend: false` on the circular track and show the legend on the linear one (as Chromoscope does), otherwise add the inner track's categories and colours to the outer track's colour `domain` and `range` (and use that same `domain` and `range` on the inner track), so the one legend that is drawn lists both, as Chromoscope does; name the colours in the root subtitle only as a last resort (a circular track's title is drawn curved along its ring, too hard to read for a key); do not reorder tracks to get the legend, and do not build a key from text or empty tracks. In a dense linear view, `style.inlineLegend: true` lays a track's legend out in one line.

---

## Interaction

Linking, navigation, tooltips and zoom-dependent detail.

1. When showing an overview and its detail, let the overview show the whole chromosome or genome and carry a `mark: "brush"` layer in an overlay (`alignment: "overlay"`), with the brush's `x.linkingId` equal to the detail's `linkingId` (on the detail view or its x channel), because if both show the same region the brush fills the view and cannot move, for working navigation.
2. When the query asks for overview and detail, zooming or navigation, include a brush, because it is how a reader selects the region to inspect, for interactive navigation.
3. When writing a `visibility` condition, use `measure: "width"` with `threshold: "|xe-x|"` to hide a label wider than its interval, or `measure: "zoomLevel"` to hide marks while more base pairs than the threshold are visible, and add `transitionPadding: 10`, because these are the conditions Gosling applies per mark, for zoom-appropriate detail.
4. When a track's values cannot be read from an axis, or the query asks for it, add a tooltip with position and the value field, but not on every track by default, because values should be retrievable without cluttering every track, for details on demand.

---

## Additions

What to add beyond the request, and how.

1. When the query is underspecified (it leaves open the chart type, the tracks, the region, or how to present the data), consider additions that help interpret the data: an overview with a brush for a region shown without navigation, a shared `linkingId` for tracks over the same region, a cytoband or gene annotation track for context, a subtitle saying what the data is (sample, cell line, assay), or tooltips with position, value, sample or gene name, because a minimal answer to an open query leaves out what a reader needs, for a more useful visualization.
2. When adding something, make it fit the query's intent and never contradict or distract from it, because an addition that competes with the request makes the answer worse, for focus.
3. When adding a track or feature, hold it to the same conventions as requested elements (centromeres, strand direction, visibility conditions, the same assembly), because a flawed addition misleads like any other flaw, for consistent quality.
4. When the data or the request has a limitation (a sample or region the catalog lacks, a request that cannot be drawn exactly), say so in a title or subtitle, because disclosing a limitation lets the reader judge the result, for transparency.
