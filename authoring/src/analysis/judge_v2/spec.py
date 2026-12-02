"""judge_inputs.spec_declared — everything readable from the spec alone.

No catalog, no query, no render. This is the group the rubric says to build
first, because it supplies most of the deterministic checks.

The central piece is `walk`, which flattens a Gosling spec into one record per
track while remembering the view each track sits in and what that view declares.
Gosling nests views arbitrarily and lets tracks inherit `data`, domains and
dimensions from an enclosing view, so a flat regex pass over the JSON gets these
wrong — an earlier analysis pass conflated marks and data types across sibling
tracks exactly that way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CHANNELS = (
    "x", "xe", "x1", "x1e", "y", "ye", "y1", "y1e",
    "row", "column", "color", "size", "text", "opacity", "stroke", "strokeWidth",
)

# Channels that carry position rather than a data value. Used by the inline-values
# annotation test: a block whose fields feed only these describes a region.
# y is NOT here — on a genomic-x chart y carries the value, so a field bound to y
# is a measurement. y counts as positional only when itself typed genomic, which
# happens on matrix tracks; `is_positional` handles that case.
POSITIONAL_CHANNELS = frozenset({"x", "xe", "x1", "x1e"})
_Y_CHANNELS = frozenset({"y", "ye", "y1", "y1e"})


def is_positional(channel: str, definition: dict) -> bool:
    """Whether a binding carries position rather than a measurement."""
    if channel in POSITIONAL_CHANNELS:
        return True
    if channel in _Y_CHANNELS:
        return definition.get("type") == "genomic"
    return False

GENOMIC_CHANNELS = frozenset({"x", "xe", "x1", "x1e"})


@dataclass
class Track:
    path: str                       # where in the spec, for reporting
    view_path: str                  # the enclosing view
    mark: str | None
    data: dict | None               # resolved: own block, else inherited
    data_inherited: bool
    channels: dict[str, dict]       # channel -> its definition
    axis: str | None                # `axis` on a genomic channel, if declared
    has_y: bool
    title: str | None
    width: Any = None
    height: Any = None
    linking_id: str | None = None
    # the linkingId of the enclosing overlay group's own x: Gosling's layers
    # inherit it, so a layer carries it without declaring it
    group_linking_id: str | None = None
    visibility: list | None = None
    tooltip: bool = False
    tooltip_items: list = field(default_factory=list)  # the declared tooltip entries
    data_transform: list = field(default_factory=list)  # track-level `dataTransform`
    assembly: Any = None            # in effect: own, else nearest enclosing view/root
    overlay_group: str | None = None  # path of the enclosing overlay, if any
    # region drawn: own `x.domain`, else the inherited `xDomain`. Gosling draws
    # every track with its own x scale, so tracks of one view can differ
    x_domain: dict | None = None


@dataclass
class View:
    path: str
    layout: str | None
    arrangement: str | None
    alignment: str | None
    static: bool
    x_domain: dict | None
    width: Any
    height: Any
    linking_id: str | None = None
    track_paths: list[str] = field(default_factory=list)
    depth: int = 0


@dataclass
class ParsedSpec:
    tracks: list[Track]
    views: list[View]
    root: dict

    def tracks_of(self, view_path: str) -> list[Track]:
        return [t for t in self.tracks if t.view_path == view_path]


def _is_view(node: Any, in_tracks: bool) -> bool:
    """Whether a node is a VIEW rather than a track container.

    A node holding `tracks` is not automatically a view: an overlay group holds
    tracks too, and `alignment: "overlay"` is what distinguishes them. Counting
    overlay groups as views inflates the view count, which then feeds the
    coordination, brush and equal-width conventions and the per-view axis check —
    a single-view spec with one overlay group read as two views, and the judge
    was handed "brush applies" for a spec with nothing to brush between.

    But only INSIDE a `tracks` list. In a `views` list (or at the root) an
    `alignment: "overlay"` node is a view whose tracks are overlaid. Rejecting
    it there lost the view entirely: its xDomain belonged to no view, so a chr1
    overview with a brush, above a genome-wide "detail", got `view_order: not
    applicable` and a perfect layout score.
    """
    if not isinstance(node, dict):
        return False
    if node.get("alignment") == "overlay" and in_tracks:
        return False
    return (isinstance(node.get("tracks"), list)
            or isinstance(node.get("views"), list))


def _channels_of(node: dict) -> dict[str, dict]:
    out = {}
    for ch in CHANNELS:
        v = node.get(ch)
        if isinstance(v, dict):
            out[ch] = v
    return out


def _axis_of(channels: dict) -> str | None:
    """The `axis` declared on a genomic channel, if any. Gosling puts axis on the
    channel, not the track."""
    for ch in ("x", "xe", "x1"):
        d = channels.get(ch)
        if isinstance(d, dict) and d.get("axis"):
            return d["axis"]
    return None


def _x_domain(own: dict, parent: dict, ctx: dict) -> dict | None:
    """See Track.x_domain. Own x channel, then the overlay parent's, then xDomain."""
    for d in ((own.get("x") or {}).get("domain"), (parent.get("x") or {}).get("domain"),
              ctx.get("xDomain")):
        if isinstance(d, dict):
            return d
    return None


def walk(spec: dict) -> ParsedSpec:
    """Flatten a spec into tracks and views, resolving inheritance."""
    tracks: list[Track] = []
    views: list[View] = []

    def visit(node: Any, path: str, inherited: dict, view_path: str,
              overlay: str | None, depth: int, in_tracks: bool = False) -> None:
        if isinstance(node, list):
            for i, child in enumerate(node):
                visit(child, f"{path}[{i}]", inherited, view_path, overlay, depth, in_tracks)
            return
        if not isinstance(node, dict):
            return

        own_data = node.get("data") if isinstance(node.get("data"), dict) else None
        ctx = dict(inherited)
        if own_data:
            ctx["data"] = own_data
        for key in ("xDomain", "width", "height", "static", "assembly"):
            if key in node:
                ctx[key] = node[key]

        # A node carrying a `mark` is a track or an overlay parent, never a view.
        if not node.get("mark") and _is_view(node, in_tracks):
            v = View(
                path=path or "/",
                layout=node.get("layout") or ctx.get("layout"),
                arrangement=node.get("arrangement"),
                alignment=node.get("alignment"),
                static=bool(ctx.get("static")),
                x_domain=ctx.get("xDomain") if isinstance(ctx.get("xDomain"), dict) else None,
                width=ctx.get("width"),
                height=ctx.get("height"),
                # linkingId sits on views and on x-channels, never on tracks;
                # missing the view-level ones makes brush links look orphaned
                linking_id=node.get("linkingId"),
                depth=depth,
            )
            views.append(v)
            # Gosling copies a view's own title onto its tracks; not further down
            ctx["view_title"] = node.get("title")
            if node.get("layout"):
                ctx["layout"] = node["layout"]
            here = v.path
            # `alignment: overlay` on a view makes its children one overlay group
            child_overlay = here if node.get("alignment") == "overlay" else overlay
            for key in ("views", "tracks"):
                if isinstance(node.get(key), list):
                    for i, child in enumerate(node[key]):
                        visit(child, f"{path}/{key}[{i}]", ctx, here, child_overlay,
                              depth + 1, in_tracks=(key == "tracks"))
            return

        # a track: has a mark, or is an overlay parent holding child tracks.
        # The parent draws nothing itself; its children inherit its keys, mark too.
        if node.get("mark") or isinstance(node.get("tracks"), list) \
                or (in_tracks and ctx.get("mark")):
            mark = node.get("mark") or ctx.get("mark")
            ctx["mark"] = mark
            # Overlay children inherit the parent's channels and tooltip, each
            # overridable per key — Gosling's overlay semantics. 168 of 6683
            # train tracks carry `y` only on the parent.
            own_channels = _channels_of(node)
            x_domain = _x_domain(own_channels, ctx.get("channels", {}), ctx)
            channels = {**ctx.get("channels", {}), **own_channels}
            tooltip = node.get("tooltip", ctx.get("tooltip"))
            transform = node.get("dataTransform", ctx.get("dataTransform"))
            ctx["channels"] = channels
            ctx["tooltip"] = tooltip
            ctx["dataTransform"] = transform
            # the title as drawn: an overlay group keeps only its own, and passes
            # it to its layers; a plain track falls back to the view's
            group = isinstance(node.get("tracks"), list)
            group_link = ctx.get("group_linking_id")
            if group:
                ctx["group_linking_id"] = node.get("linkingId") or (own_channels.get("x") or {}).get("linkingId")
            title = node.get("title") if group else node.get("title") or ctx.get("view_title")
            if group:
                ctx["view_title"] = title
            t = Track(
                path=path,
                view_path=view_path,
                mark=mark,
                data=own_data or ctx.get("data"),
                data_inherited=own_data is None and ctx.get("data") is not None,
                channels=channels,
                axis=_axis_of(channels),
                has_y="y" in channels,
                title=title,
                width=node.get("width", ctx.get("width")),
                height=node.get("height", ctx.get("height")),
                # OWN channels only: an inherited x would repeat the parent's
                # linkingId on every child and hide a genuine orphan
                linking_id=node.get("linkingId")
                or (own_channels.get("x", {}) or {}).get("linkingId"),
                group_linking_id=group_link,
                visibility=node.get("visibility"),
                tooltip=bool(tooltip),
                tooltip_items=[i for i in tooltip if isinstance(i, dict)]
                if isinstance(tooltip, list) else [],
                data_transform=[x for x in transform if isinstance(x, dict)]
                if isinstance(transform, list) else [],
                assembly=ctx.get("assembly"),
                overlay_group=(path if node.get("alignment") == "overlay" else overlay),
                x_domain=x_domain,
            )
            if t.mark and not group:
                tracks.append(t)
                for v in views:
                    if v.path == view_path:
                        v.track_paths.append(path)
            child_overlay = t.overlay_group
            if isinstance(node.get("tracks"), list):
                for i, child in enumerate(node["tracks"]):
                    visit(child, f"{path}/tracks[{i}]", ctx, view_path, child_overlay,
                          depth + 1, in_tracks=True)
            return

        for k, v in node.items():
            if isinstance(v, (dict, list)):
                visit(v, f"{path}/{k}", ctx, view_path, overlay, depth)

    root_ctx: dict = {}
    for key in ("xDomain", "width", "height", "static", "assembly", "layout"):
        if key in spec:
            root_ctx[key] = spec[key]
    visit(spec, "", root_ctx, "/", None, 0)
    return ParsedSpec(tracks=tracks, views=views, root=spec)
