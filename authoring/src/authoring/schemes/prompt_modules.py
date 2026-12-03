"""Shared Gosling.js spec reference for all authoring schemes.

Pure grammar knowledge only: data types, marks, channels, view structure,
interactions, and spec format. No task-driven design decisions or
infrastructure/tool descriptions.

Single combined export:
  GOSLING_SPEC_REFERENCE

Individual section exports (backward compat for other schemes):
  ENCODING_RULES, TRACK_SPEC_REFERENCE, VIEW_STRUCTURE,
  INTERACTION_LINKAGE, SPEC_STRUCTURE
"""


ENCODING_RULES = """
## Gosling data types and encoding rules

**If the user explicitly requests a specific mark type, layout, or visual style, always use what the user asked for, overriding any default rules below.**

By data type (default mark and required data block properties):
- **bigwig** (signal tracks) → mark: bar, line, area, or point. Data block: `{{"type": "bigwig", "url": "..."}}`. Optional: `"column"` (field name for middle position, default `"position"`), `"binSize"` (genomic interval binning). Default fields: `start`, `end` (genomic), `position` (genomic, middle point), `peak` (quantitative). Check the data catalog for any dataset-specific field names.
- **matrix/cooler** (contact maps) → mark: rect as heatmap. Data block: `{{"type": "matrix", "url": "..."}}`. Optional: `"binSize"` for aggregation. Hardcoded fields: `xs`, `xe`, `ys`, `ye` (genomic), `value` (quantitative). Both x and y channels must be `"type": "genomic"`. Use named color range presets: `"warm"`, `"grey"`, `"viridis"`, `"hot"`, `"cividis"`, `"bupu"`, `"rdbu"`, `"spectral"`, `"pink"`.
- **multivec** (multi-sample signals) → mark depends on task. Data block: `{{"type": "multivec", "url": "...", "row": "<row_field>", "column": "position", "value": "<value_field>", "categories": [...]}}`. The `row` property names the categorical field (use in `row`/`color` channels). The `value` property names the quantitative field (use in `y`/`color` channels). `categories` filters which rows to include. Other fields: `start`, `end`, `position` (genomic). **binSize rules**: only set `"binSize": 5` for **bar marks**. For all other marks (line, area, rect, point), do NOT set binSize. For **multivec heatmaps**, use `mark: "rect"` mapping `x`/`xe` to bin boundaries, `row` to the categorical field, and `color` to the value field (quantitative).
- **vector** (single-sample signal) → mark: bar, area, or line. Data block: `{{"type": "vector", "url": "...", "column": "position", "value": "peak"}}`. Optional: `"binSize"` (genomic interval binning). Default fields: `position` (genomic), `peak` (quantitative), `start`, `end` (genomic interval boundaries). Check the data catalog for any dataset-specific field names.
- **beddb** (gene annotations) → use overlay with multiple marks. Data block requires explicit field index mapping:
  ```
  {{"type": "beddb", "url": "...",
    "genomicFields": [{{"index": 1, "name": "start"}}, {{"index": 2, "name": "end"}}],
    "valueFields": [{{"index": 5, "name": "strand", "type": "nominal"}}, {{"index": 3, "name": "name", "type": "nominal"}}],
    "exonIntervalFields": [{{"index": 12, "name": "start"}}, {{"index": 13, "name": "end"}}]
  }}
  ```
  If the beddb file contains gene annotations with exon structure (i.e., `exonIntervalFields` is specified in the data block), the data produces records with a `type` field: `"gene"` for whole-gene spans and `"exon"` for individual exons. Use `dataTransform` filters to render different layers: filter `type: "gene"` for rule marks (gene body lines), text marks (gene name labels), and strand markers; filter `type: "exon"` for rect marks (exon blocks). For strand separation, use `row: {{"field": "strand", "type": "nominal", "domain": ["+", "-"]}}` and `color` with strand-based domain/range on the parent overlay view. Not all beddb files have exon structure — check the data catalog for available fields.
- **csv** → mark varies. Data block: `{{"type": "csv", "url": "...", "chromosomeField": "<col_name>", "genomicFields": ["<col1>", "<col2>", ...]}}`. **Use exact column names from the dataset's `fields` in data_info.** Optional: `"separator"` (default comma; use `"\t"` for TSV files), `"chromosomePrefix"` (strip a prefix from chromosome names, e.g., `"hs"` converts "hs1" to "chr1"), `"headerNames"` (array listing ALL column names in order when the file has no header row; these become the field names for channels and genomicFields), `"sampleLength"` (max rows, default 1000). For CSV-based link/arc data (e.g., segmental duplications), list all four genomic position fields in `genomicFields` (start1, end1, start2, end2 for two endpoints) and set `chromosomeField` to the chromosome column. Each field then maps to x, xe, x1, x1e channels. For link data spanning two different chromosomes, use `"genomicFieldsToConvert"` instead of chromosomeField+genomicFields:
  `"genomicFieldsToConvert": [{{"chromosomeField": "chr1", "genomicFields": ["start1", "end1"]}}, {{"chromosomeField": "chr2", "genomicFields": ["start2", "end2"]}}]`.
  The top-level `chromosomeField` is not needed when using `genomicFieldsToConvert`. For long-format link data where each row is one endpoint sharing an ID, use `"longToWideId": "<id_field>"` to pivot; second-endpoint fields get a `_2` suffix.
- **vcf** (variants) → mark: point, rect, or text. Data block: `{{"type": "vcf", "url": "...", "indexUrl": "..."}}`. Both url and indexUrl required. Optional: `"sampleLength"`. Standard fields: `POS` (genomic), `ID`, `REF`, `ALT` (nominal), `QUAL` (quantitative). Additional fields (e.g., `MUTTYPE`, `SUBTYPE`, `DISTPREVLOGE`) are dataset-specific — check `optionalFields` in the data catalog. **CRITICAL: VCF data does NOT have an end position field by default. Do NOT use `xe` on VCF tracks unless the data catalog explicitly lists an end-position field. Using a non-existent field as `xe` will cause a blank visualization.**
- **bam** (alignments) → mark: rect for reads (also point, line, triangle), bar/area for coverage. Data block: `{{"type": "bam", "url": "...", "indexUrl": "..."}}`. Optional: `"loadMates": true` (load mate pairs), `"maxInsertSize": <number>` (insert size threshold). Available fields: `start`, `end` (genomic), `strand` (nominal), `insertSize` (quantitative), `svType` (nominal, structural variant class), `numMates` (quantitative), `mateIds` (nominal), plus nested `substitutions` (for subjson). Requires specialized dataTransform (`coverage`, `displace`, `subjson`).
- **bed** (intervals) → Data block: `{{"type": "bed", "url": "...", "indexUrl": "..."}}`. Optional: `"customFields"` for extended BED columns, `"sampleLength"`.
- **gff** (gene features) → Data block: `{{"type": "gff", "url": "...", "indexUrl": "...", "attributesToFields": [{{"attribute": "Name", "defaultValue": "unknown"}}]}}`.
- **json** (inline data) → Data block: `{{"type": "json", "values": [...], "chromosomeField": "...", "genomicFields": [...]}}`.
"""


TRACK_SPEC_REFERENCE = """
## Gosling track spec reference

A Gosling track is a JSON object with data, mark, and channel encodings. Tracks and views can have `title` and `subtitle` properties for labeling.

### Axis display
The `axis` property on x/y channels controls axis visibility: `"top"`, `"bottom"` for x; `"left"`, `"right"` for y; `"none"` to hide the axis. **When multiple tracks are stacked in the same view, show the genomic x-axis on only one track** (typically the first track or the gene annotation track). Set `"axis": "none"` on all other tracks to avoid redundant axes. Also use `"axis": "none"` on matrix heatmaps, brush tracks, and overlay child tracks that inherit the axis from the parent.

### Channel types
- `"genomic"`: for genomic position fields (x, xe, x1, x1e, y/ye for matrix)
- `"quantitative"`: for numerical value fields (y for signal, color for heatmaps)
- `"nominal"`: for categorical fields (color, row, text)

### Channels by mark type
- **bar**: x (genomic, required), y (quantitative). Optional: xe (genomic, for interval data with start/end), row, color, strokeWidth, opacity.
- **area**: x (genomic, required), y (quantitative). Optional: row, color, strokeWidth.
- **line**: x (genomic), y (quantitative). Optional: row, color, strokeWidth. No xe.
- **point**: x (genomic), y (quantitative), size (quantitative or value). Optional: row, color, strokeWidth, opacity. Do not set `size` unless the user explicitly requests a specific point size — Gosling's default is appropriate. If you must set it, use small values (3-7).
- **rect**: x + xe (both genomic, required). For matrix: also y + ye (genomic). Color for value encoding. Optional: row, strokeWidth, opacity.
- **text**: x (genomic), xe (genomic), text (nominal, required — specifies which field to render). Optional: row, color, opacity. Set `"stretch": true` at the track level to stretch text to fill available space (sequence logo style).
- **rule**: x (genomic) for vertical rules, y (quantitative) for horizontal rules. Supports style properties: `dashed`, `linePattern`, `curve`.
- **withinLink**: x, xe, x1, x1e (all four genomic fields required). Draws arcs connecting two genomic regions within a view. Each pair defines one endpoint: x/xe for one end, x1/x1e for the other. The x and x1 channels can each have their own `domain` property to restrict which genomic region that endpoint covers. Use `"y": {{"flip": true}}` to flip arc direction (e.g., arcs curving downward). For dense arc diagrams, set `opacity` to a low value. Style: `linkStyle` (`"elliptical"`, `"circular"`, `"straight"`). **For link marks, use `stroke` (not `color`) to set the arc line color.** Use `stroke: {{"field": "...", "type": "nominal"}}` for data-driven coloring of arcs, or `stroke: {{"value": "<color>"}}` for a constant color.
- **betweenLink**: connects two genomic intervals that are visually separated across tracks. Uses x/xe for one interval and x1/x1e for the other. Use for band connection visualizations: place a rect track (interval band), then a betweenLink track (arcs), then another rect track (second interval band). The arcs visually bridge between the two rect bands. Use `withinLink` only when both endpoints are in the same track; use `betweenLink` when the connection spans between separate tracks.
- **triangleRight/triangleLeft/triangleBottom**: x (genomic), size (value). Used for strand direction arrows and centromere markers.
- **brush**: x with linkingId only. No data needed.

### Y channel properties
- `zeroBaseline` (boolean, default true): whether y-axis starts from zero. Set to false for data that doesn't need a zero baseline.
- `flip` (boolean): invert y-axis direction.
- `baseline` (number or string): custom baseline value.
- `axis` ("left" or "right"): which side to show the y-axis.
- `grid` (boolean): when true, draws horizontal gridlines at y-axis tick positions.
- `range` (array, e.g. `[0, 60]`): constrains the output pixel range for the y channel, similar to how `range` works on size channels.
- `ye` channel: a second quantitative y-channel defining a range with `y`. Map `y` to a min field and `ye` to a max field to render bars/rects spanning a value range. When multivec data uses `binSize`, additional aggregated fields for min/max values may become available for range encoding.

### Stacked vs. stratified patterns for multi-sample data
When visualizing multiple categories (e.g., samples from multivec data):
- **Stacked**: Map the categorical field to `color` only, with NO `row` channel. Values stack within the same row. Use for "stacked bar/area chart."
- **Stratified / multi-row**: Map the categorical field to BOTH `row` and `color`. Each category gets its own horizontal row (or ring in circular layout). Use for "separate rows", "stratified", or "multi-row."
- **Overlaid**: Map the categorical field to `color` only, no `row`. For point/line marks, this overlays them in the same space.

### Row channel for stratification
`"row": {{"field": "<categorical_field>", "type": "nominal"}}` splits a track into separate horizontal rows. Can include `"domain"`, `"legend": true`, and `"padding"` (0-1, controls vertical spacing between rows).

### Color with explicit domain/range
For categorical data with specific color assignments, provide explicit domain and range:
```json
"color": {{
  "field": "strand", "type": "nominal",
  "domain": ["+", "-"],
  "range": ["#7585FF", "#FF8A85"]
}}
```
When automatic color assignment is fine, simply use `"color": {{"field": "<field>", "type": "nominal", "legend": true}}` without domain/range. Gosling will assign a default palette. Add `"legend": true` to display a color legend.

For quantitative color (heatmaps), use named range presets: `"warm"`, `"hot"`, `"viridis"`, `"grey"`, `"cividis"`, `"bupu"`, `"rdbu"`, `"spectral"`, `"pink"`.

### Gosling defaults (light theme)
Do not set these properties unless the user requests a specific value — Gosling handles them automatically:

**Common mark defaults** (applied to all marks unless overridden):
- **color**: `#E79F00` (first of the default nominal palette)
- **size**: `1`
- **stroke**: `"black"`
- **strokeWidth**: `0` (no visible stroke)
- **opacity**: `1`

**Per-mark overrides**:
- **point**: size `3`
- **rule**: strokeWidth `1`
- **link** (withinLink/betweenLink): strokeWidth `1`
- **text**: textAnchor `"middle"`, textFontWeight `"normal"`
- **brush**: color `"gray"`, opacity `0.3`, stroke `"black"`, strokeWidth `1`

**Nominal color palette**: `["#E79F00", "#029F73", "#0072B2", "#CB7AA7", "#D45E00", "#57B4E9", "#EFE441"]` — assigned automatically when no `range` is specified on a nominal color channel.

**Root defaults**: background `"white"`, title font size `18`, subtitle font size `16`, title aligned left, bold. Mouse position indicator enabled.

**Track defaults**: background `"transparent"`, title font size `24`, title aligned left, outline `"black"` with width `1`.

**Legend defaults**: positioned at top, white background (0.7 opacity), label font size `12`.

**Axis defaults**: label font size `12`, includes `"chr"` prefix, grid color `#E3E3E3`, grid stroke width `1`.

### Aggregate property on channels
The `x`, `xe`, `y` channels support an `aggregate` property: `"max"`, `"min"`, `"mean"`, `"bin"`, `"count"`. Useful for binning genomic data or computing summary statistics within intervals.

### The overlay pattern
Overlay combines multiple marks in the same space. The parent holds any properties shared across all children (data, x, xe, y, row, color, stroke, strokeWidth, opacity, style, visibility, tooltip, width, height). Each child holds only properties that differ between layers (mark, dataTransform, and any channel overrides). Overlay can also work with different data sources via nested track structures.

```json
{{
  "alignment": "overlay",
  "data": {{...}},
  "x": {{...}},
  "y": {{...}},
  "width": 700, "height": 180,
  "tracks": [
    {{"mark": "line"}},
    {{"mark": "point", "size": {{"field": "peak", "type": "quantitative"}}}}
  ]
}}
```

Overlay with dataTransform filters (e.g., gene annotation with strand separation):
```json
{{
  "alignment": "overlay",
  "data": {{...}},
  "tracks": [
    {{"dataTransform": [{{"type": "filter", "field": "strand", "oneOf": ["+"]}}], "mark": "triangleRight"}},
    {{"dataTransform": [{{"type": "filter", "field": "strand", "oneOf": ["-"]}}], "mark": "triangleLeft"}}
  ]
}}
```

Brush is implemented as an overlay track on top of a visualization:
```json
{{
  "alignment": "overlay",
  "tracks": [
    {{"mark": "bar", "x": {{...}}, "y": {{...}}}},
    {{"mark": "brush", "x": {{"linkingId": "detail-view"}}}}
  ]
}}
```

When overlaying point marks on line marks, constrain point size with a `"range"` property to keep points small: `"size": {{"field": "...", "type": "quantitative", "range": [0, 2]}}`. The `range` property specifies the output pixel range.

`"overlayOnPreviousTrack": true` overlays a track on the preceding one without needing the overlay alignment pattern. Useful for overlaying tracks with entirely different data sources — each track keeps its own independent data, mark, and encoding while sharing the same visual space. Chain multiple tracks with this property to layer several independent sources.

**CRITICAL: for VCF and BAM data, NEVER use `overlayOnPreviousTrack` — it will not render. Instead, use `"alignment": "overlay"` with data and shared channels on the parent, and only mark-specific overrides on the children:**
```json
{{
  "alignment": "overlay",
  "data": {{"type": "vcf", "url": "...", "indexUrl": "..."}},
  "mark": "rect",
  "x": {{"field": "POS", "type": "genomic"}},
  "color": {{"field": "MUTTYPE", "type": "nominal"}},
  "row": {{"field": "MUTTYPE", "type": "nominal"}},
  "width": 600, "height": 80,
  "tracks": [
    {{}},
    {{"mark": "text", "text": {{"field": "MUTTYPE", "type": "nominal"}}, "color": {{"value": "white"}}}}
  ]
}}
```

### dataTransform
Use dataTransform to filter, compute, or reshape data before rendering:
- `{{"type": "filter", "field": "...", "oneOf": [...]}}` — keep rows matching values. Add `"not": true` to exclude.
- `{{"type": "filter", "field": "...", "inRange": [min, max]}}` — numeric range filter.
- `{{"type": "filter", "field": "...", "include": "substring"}}` — substring match (case-sensitive).
- `{{"type": "log", "field": "...", "base": 10}}` — log transform. Optional: `"newField"`.
- `{{"type": "concat", "fields": ["f1", "f2"], "separator": " ", "newField": "combined"}}` — concatenate fields.
- `{{"type": "replace", "field": "...", "replace": [{{"from": "old", "to": "new"}}], "newField": "..."}}` — value replacement.
- `{{"type": "svType", "firstBp": {{"chrField": "chrom1", "posField": "start1", "strandField": "strand1"}}, "secondBp": {{"chrField": "chrom2", "posField": "start2", "strandField": "strand2"}}, "newField": "svclass"}}` — classify structural variants (DEL/DUP/INV/TRA) from paired breakpoints.
- For BAM data:
  - `{{"type": "coverage", "startField": "start", "endField": "end"}}` — compute read coverage.
  - `{{"type": "displace", "method": "pile", "boundingBox": {{"startField": "start", "endField": "end", "padding": 5, "isPaddingBP": true}}, "newField": "pileup-row"}}` — pile reads into non-overlapping rows. `isPaddingBP` controls whether padding is in base pairs (true) or pixels (false).
  - `{{"type": "subjson", "field": "substitutions", "genomicField": "pos", "baseGenomicField": "start", "genomicLengthField": "length"}}` — extract nested JSON arrays (e.g., per-base substitutions) and position them relative to the read's start coordinate.

### Displacement (piling / spreading overlapping marks)
To avoid overlapping marks (e.g., piled-up point marks or gene annotations), use the `displacement` track property — NOT a dataTransform, and NOT a y channel:
```json
"displacement": {{"type": "pile", "padding": 3.5}}
```
This automatically stacks overlapping marks vertically. No y channel is needed — Gosling handles the vertical positioning. Valid displacement types: `"pile"` (stack vertically) and `"spread"` (spread apart).

Only use the more verbose `displace` dataTransform when you need advanced control like `maxRows` or a computed row field for stratification (e.g., BAM read pileup with `newField: "row"` mapped to a `row` channel).

### Interval (x + xe) vs. point (x only)
When data has both start and end genomic fields, decide based on the mark's purpose: use `x` + `xe` for marks that span intervals (rect, rule, text, area), use `x` only for marks that represent single positions (point). For example, gene annotations span intervals (use xe), but individual variants are point positions (no xe).

### Semantic zoom / visibility conditions
The `visibility` property controls when marks appear based on zoom level:
```json
"visibility": [{{
  "operation": "less-than",
  "measure": "width",
  "threshold": "|xe-x|",
  "transitionPadding": 30,
  "target": "mark"
}}]
```
- `measure`: `"width"` (mark width in pixels) or `"zoomLevel"` (visible base pairs).
- `threshold`: a number or `"|xe-x|"` (dynamic, equals mark width).
- `operation`: `"less-than"`, `"greater-than"`, `"LT"`, `"GT"`, `"LTET"`.
- `target`: `"mark"` (individual marks) or `"track"` (entire track).
Multiple conditions in the array are ANDed: all must be satisfied for the mark/track to display. Useful for showing text labels only when zoomed in enough, or hiding overview tracks at detail zoom.

### Style properties
The `style` object on a track or view controls visual appearance:
- `background`, `backgroundOpacity`: track background color.
- `textFontSize`, `textFontWeight`, `textAnchor`, `textStrokeWidth`: text mark styling. Set `textStrokeWidth: 0` to remove text outlines.
- `linkStyle`: `"elliptical"`, `"circular"`, or `"straight"` for link marks.
- `matrixExtent`: `"full"`, `"upper-right"`, or `"lower-left"` for matrix heatmaps.
- `inlineLegend`: boolean for compact legend display.
- `dashed`: `[dashLength, gapLength]` for rule mark patterns.
- `linePattern`: `{{"type": "triangleRight"|"triangleLeft", "size": <number>}}` for rule marks. Draws directional triangles along the rule (e.g., gene strand direction).
- `dx`, `dy`: pixel offsets for text positioning.
- `outline`, `outlineWidth`: border around marks.
- `align`: `"left"` (default) or `"right"`. For triangle marks, controls alignment relative to genomic position. Use `"right"` on `triangleLeft` marks.
- `enableSmoothPath`: boolean for smooth curves on line/area marks.
- `withinLinkVerticalLines`: boolean, renders vertical connector lines at link endpoints.
- `linkMinHeight` (0-1): minimum arc height proportion for link marks.
- `linkConnectionType`: `"corner"` or `"curve"` for betweenLink connection rendering.
- `mouseOver`: sub-object `{{"stroke": "<color>", "strokeWidth": <number>}}` defining hover state styling.

### Tooltip
Add tooltips for interactive data inspection:
```json
"tooltip": [
  {{"field": "start", "type": "genomic", "alt": "Start"}},
  {{"field": "peak", "type": "quantitative", "alt": "Value", "format": ".2"}},
  {{"field": "sample", "type": "nominal", "alt": "Sample"}}
]
```
The `alt` property sets the display label. Use `"format"` with d3-format syntax (e.g., `".2"` for two decimal places) for quantitative fields.

### Static value channels
Any visual channel (color, stroke, strokeWidth, opacity, size) can be set to a constant value instead of mapping to a field: `"<channel>": {{"value": <constant>}}`. Examples:
- `"size": {{"value": 2}}` on area/line marks controls line thickness.
- `"stroke": {{"value": "<color>"}}, "strokeWidth": {{"value": <number>}}` adds outlines or separators between marks. Use a contrasting stroke color (e.g., white between stacked areas for visual separation, or a dark color for outlines).
- `"opacity": {{"value": <low_number>}}` makes marks semi-transparent (useful for dense overlaid data).
- `"color": {{"value": "none"}}` hides mark fill entirely (useful when only stroke should be visible).
Note: `stroke` and `strokeWidth` are top-level track channels, NOT inside the `style` object.

### Channel-level domain vs. view-level xDomain
- **View-level `xDomain`**: constrains the visible genomic region for ALL tracks in a view.
- **Channel-level `domain`**: constrains just one channel's genomic range. Set on individual x, x1 channels. Important for withinLink marks where the two endpoints may map to different genomic intervals.

Only include channels that are relevant to the chosen mark. Do not add channels that have no corresponding field in the dataset.

### Mouse events
`"mouseEvents": {{"click": true, "mouseOver": true}}` enables interactive events on a track. Add `"groupMarksByField": "<field>"` to highlight all marks sharing a field value on hover/click.

### Displacement (track-level)
`"displacement": {{"type": "pile", "padding": 3.5}}` piles marks to avoid overlap (alternative to the `displace` dataTransform). `"type": "spread"` distributes marks evenly instead of stacking. This is a top-level track property, not a dataTransform.
"""


VIEW_STRUCTURE = """
## View structure

A track renders one dataset with one encoding. A view is a container for one or more tracks sharing a genomic axis.

Alignment within a view:
- "stack" (default): separate row per track.
- "overlay": tracks on top of each other. Shared properties (data, x, xe, y, row) go on the parent view; mark-specific properties (mark, color, size, opacity, stroke, strokeWidth, text) go on each track. The parent view must have width and height.

Arrangement between views:
- "parallel" / "vertical": vertical stacking.
- "serial" / "horizontal": side by side.

An overlay view (with `"alignment": "overlay"`, `"data"`, shared channels, `"width"`, `"height"`, and `"tracks"`) can be placed:
- As a direct child in a `"views"` array, alongside other views
- As an entry in a `"tracks"` array, alongside regular track objects (behaves as a compound track)

`spacing` (number): gap between tracks/views in pixels. Use `"spacing": 0` for visually seamless tracks (e.g., band connections, tightly coupled track sets). In circular layout, spacing is relative to track height.

`xOffset`, `yOffset` (number): pixel offsets for positioning a view relative to its default layout position.
"""


INTERACTION_LINKAGE = """
## Interaction and linkage

`linkingId` (string): assigns a shared navigation scope to views. Views with the same `linkingId` zoom and pan together.

Brush marks create interactive region selectors. A brush is overlaid on a view and its `x.linkingId` connects it to a detail view: zooming the brush updates the detail view's visible range. The detail view's `xDomain` should have a narrower initial interval (e.g., `{{"chromosome": "chr1", "interval": [1, 50000000]}}`) so the brush visually covers only a portion of the overview, not the entire track. Keep the channel encodings (y, color, etc.) consistent between overview and detail — do not add `range`, flip axes, or change color values in one but not the other.

`zoomLimits: [min, max]` constrains the zoom range in base pairs. Useful for preventing over-zooming or under-zooming.
"""


SPEC_STRUCTURE = """
## Gosling spec structure

A Gosling spec is a single root object. It either contains "tracks" (leaf) or "views" (branch), never both.

Single-view: {{ "layout": "linear", "tracks": [...], "width": 700, "height": 180 }}

Multi-view: {{ "arrangement": "parallel", "views": [{{ "linkingId": "shared", "tracks": [...] }}, ...] }}

Key constraints:
1. "views" and "tracks" are mutually exclusive at any level.
2. Properties on a parent view are inherited by children unless overridden.
3. Leave `assembly` out for hg38 data (Gosling's default); set it at the root only when the dataset uses another assembly. Supported: `"hg38"`, `"hg19"`, `"mm10"`, `"mm9"`, or `"unknown"` (hides chr prefix in labels). For custom assemblies: `[["chrName", length], ...]`.
4. If the user mentions a specific chromosome or region, set xDomain at the root or view level (never on a track). Format: `{{ "chromosome": "chr1" }}` or `{{ "chromosome": "chr1", "interval": [start, end] }}`. Use `"chr"` prefix for standard human/mouse assemblies (hg38, hg19, mm10, mm9). For custom assemblies (e.g., `[["U00096.3", 4641652]]`), use the chromosome name exactly as defined in the assembly array. For single-sequence custom assemblies (e.g., viral genomes), use `{{"interval": [start, end]}}` without a chromosome field.
5. For circular layout, set `"layout": "circular"` at the root level. Set `"centerRadius"` (0-1, default 0.3) to control the inner hole size. Gosling visualizations are interactive (zoom/pan) by default. Only set `"static": true` if the user explicitly requests a non-interactive or static view. Tracks stack as concentric rings from outside in: the first track is the outermost ring. In circular layout, track `width` controls the diameter and `height` controls ring thickness. **Track ordering for circular layouts**: data tracks (bar, area, line) on the outermost ring, cytoband ideogram on the next ring inward, and link/arc tracks (withinLink) on the innermost ring. For linear layouts, ideograms go on top (first track).
6. Always set a `title` at the root level of the spec describing the overall visualization. Views and tracks can also have their own `title` and `subtitle` string properties for labeling.
"""


# ── Combined export ─────────────────────────────────────────────────────────

GOSLING_SPEC_REFERENCE = (
    ENCODING_RULES + TRACK_SPEC_REFERENCE
    + VIEW_STRUCTURE + INTERACTION_LINKAGE + SPEC_STRUCTURE
)


# ── Backward compatibility (used by other schemes' imports) ─────────────────

TASK_CLASSIFICATION = ""
DATASET_SELECTION = ""

DATA_FRAGMENTS = """
## Data fragments

Each data fragment represents one use of a dataset in the visualization and will become one track. Usually one dataset maps to one fragment, but a single dataset can appear more than once if it serves different visual roles (e.g., same dataset shown at two different loci).

When you register a fragment via `add_data_fragment`, the full catalog entry is automatically attached as `data_info` in the pipeline state. This includes the dataset's `url`, `type`, `fields`, and all configuration.

**When building track specs, always use `data_info` from `get_state()` to construct the data block.** Copy the `url`, `type`, and relevant fields exactly. Do not guess or invent URLs or field names.
"""
