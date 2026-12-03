from authoring.repairs import repair


# fresh dicts per use: a spec loaded from JSON never shares objects
def linked():
    return {"mark": "line", "x": {"field": "position", "type": "genomic", "linkingId": "b"}}


def overview():
    return {**linked(), "alignment": "overlay",
            "tracks": [{}, {"mark": "brush", "x": {"linkingId": "b"}}]}


def test_overlay_width_and_brush_self_link():
    s = {"views": [{"width": 900, "tracks": [overview()]},
                   {"width": 900, "xDomain": {"chromosome": "chr1"}, "tracks": [linked()]}]}
    fixed, done = repair(s)
    assert [d["rule"] for d in done] == ["overlay_width", "brush_self_link"], done
    top = fixed["views"][0]["tracks"][0]
    assert top["width"] == 900 and "linkingId" not in top["x"], top
    assert top["tracks"][1]["x"]["linkingId"] == "b"           # the brush keeps its id
    assert fixed["views"][1]["tracks"][0]["x"]["linkingId"] == "b"  # the detail too
    assert s["views"][0]["tracks"][0]["x"]["linkingId"] == "b"  # input untouched
    assert repair(fixed)[1] == []                                # idempotent
    # readable for the UI, not "/views[0]/tracks[0]"
    assert [d["where"] for d in done] == ["the line track in view 1 (genome-wide)", "the overlaid tracks in view 1 (genome-wide)"], done


def test_overlay_width_takes_only_the_views_own_width():
    # two side by side above one below, width on the root only: Gosling does
    # not pass it down, so borrowing it would draw the row twice as wide
    ov = lambda: {"alignment": "overlay", "tracks": [{"mark": "line"}]}
    s = {"width": 900, "views": [{"arrangement": "horizontal",
                                  "views": [{"tracks": [ov()]}, {"tracks": [ov()]}]},
                                 {"tracks": [ov()]}]}
    assert not [d for d in repair(s)[1] if d["rule"] == "overlay_width"]
    s["views"][0]["views"][0]["width"] = 440
    fixed, done = repair(s)
    assert [d["path"] for d in done] == ["/views[0]/views[0]/tracks[0]"], done
    assert fixed["views"][0]["views"][0]["tracks"][0]["width"] == 440


def test_brush_self_link_within_one_view():
    # Gosling links per track, so another track of the same view is a target
    one_view = {"views": [{"width": 900, "tracks": [overview(), linked()]}]}
    fixed, done = repair(one_view)
    assert [d["path"] for d in done if d["rule"] == "brush_self_link"] == ["/views[0]/tracks[0]/tracks[0]"], done
    assert fixed["views"][0]["tracks"][1]["x"]["linkingId"] == "b"
    # nothing else carries the id: nothing to drive, left to the check
    alone = {"views": [{"width": 900, "tracks": [overview()]}]}
    assert not [d for d in repair(alone)[1] if d["rule"] == "brush_self_link"]


def test_stacked_brush_is_overlaid_on_the_single_data_track():
    # a brush as a track of its own is not drawn
    line = {"mark": "line", "data": {"type": "multivec"}, "x": {"field": "position", "type": "genomic"}}
    brush = {"mark": "brush", "x": {"linkingId": "b"}}
    s = {"views": [{"xDomain": {"chromosome": "chr1"}, "tracks": [line, brush]},
                   {"tracks": [{**line, "x": {**line["x"], "linkingId": "b"}}]}]}
    fixed, done = repair(s)
    assert fixed["views"][0]["alignment"] == "overlay", fixed
    assert [d["rule"] for d in done] == ["brush_overlay"], done
    assert done[0]["where"] == "the brush track in view 1 (chr1)", done
    assert "alignment" not in s["views"][0]                      # input untouched
    assert repair(fixed)[1] == []                                # idempotent


HG19_BAM = {"type": "bam", "url": "https://s3.amazonaws.com/gosling-lang.org/data/example_higlass.bam"}


def bam_track(data=HG19_BAM):
    return {"mark": "rect", "data": data, "x": {"field": "start", "type": "genomic"}}


def test_assembly_set_to_the_datasets_build():
    # unset means hg38, which misplaces every hg19 read
    s = {"views": [{"xDomain": {"chromosome": "chr1"}, "tracks": [bam_track()]}]}
    fixed, done = repair(s)
    assert fixed["views"][0]["assembly"] == "hg19", fixed
    assert [d["rule"] for d in done] == ["assembly"], done
    assert done[0]["where"] == "the view (chr1)", done
    assert "assembly" not in s["views"][0]                       # input untouched
    assert repair(fixed)[1] == []                                # idempotent


def test_assembly_declared_or_uncatalogued_is_left_alone():
    declared = {"assembly": "hg38", "tracks": [bam_track()]}     # wrong, but a choice: the judge's call
    assert repair(declared)[1] == []
    # an uncatalogued neighbour would move with the new assembly
    other = bam_track({"type": "csv", "url": "https://example.org/mine.csv"})
    assert repair({"tracks": [bam_track(), other]})[1] == []


def test_x_axes_follow_the_first_drawn_side():
    x = lambda **k: {"field": "position", "type": "genomic", **k}
    s = {"views": [{"tracks": [{"mark": "line", "x": x(axis="bottom")}]},
                   {"tracks": [{"mark": "line", "x": x(axis="top")},
                               {"mark": "bar", "x": x()}]}]}  # second track: no default axis
    fixed, done = repair(s)
    assert [d["path"] for d in done] == ["/views[1]/tracks[0]"], done
    assert fixed["views"][1]["tracks"][0]["x"]["axis"] == "bottom"
    assert "axis" not in fixed["views"][1]["tracks"][1]["x"]
    assert repair(fixed)[1] == []                                # idempotent
    # undeclared on a view's first track is drawn on top, so it moves too
    s = {"views": [{"tracks": [{"mark": "line", "x": x(axis="bottom")}]},
                   {"tracks": [{"mark": "line", "x": x()}]}]}
    assert repair(s)[0]["views"][1]["tracks"][0]["x"]["axis"] == "bottom"
    # "none" stays off, and vertical specs are left alone
    s = {"views": [{"tracks": [{"mark": "line", "x": x(axis="top")}]},
                   {"tracks": [{"mark": "line", "x": x(axis="none")}]}]}
    assert repair(s)[1] == []
    assert repair({"orientation": "vertical", **s})[1] == []


def test_brush_with_two_data_tracks_is_left_alone():
    # overlaying would also stack the two data tracks: not a fix without intent
    t = {"mark": "line", "data": {"type": "multivec"}}
    s = {"views": [{"tracks": [t, {**t, "mark": "bar"}, {"mark": "brush", "x": {"linkingId": "b"}}]}]}
    assert repair(s)[1] == []


def test_bare_chromosome_gets_its_prefix():
    spec = {"xDomain": {"chromosome": "1", "interval": [1, 3000500]}, "tracks": [{"mark": "bar"}]}
    fixed, done = repair(spec)
    assert fixed["xDomain"]["chromosome"] == "chr1" and [d["rule"] for d in done] == ["chromosome_prefix"]
    mt = {"views": [{"xDomain": {"chromosome": "MT"}, "tracks": [{"mark": "bar"}]}]}
    assert repair(mt)[0]["views"][0]["xDomain"]["chromosome"] == "chrM"
    # already prefixed, or on a custom assembly: left alone
    assert repair({"xDomain": {"chromosome": "chr2"}, "tracks": [{"mark": "bar"}]})[1] == []
    custom = {"assembly": [["1", 1000]], "xDomain": {"chromosome": "1"}, "tracks": [{"mark": "bar"}]}
    assert repair(custom)[1] == []


def test_overlaid_view_takes_its_tracks_width():
    view = {"alignment": "overlay", "tracks": [{"mark": "bar", "width": 900}, {"mark": "brush", "width": 900}]}
    fixed, done = repair({"arrangement": "vertical", "views": [view, {"tracks": [{"mark": "bar", "width": 900}]}]})
    assert fixed["views"][0]["width"] == 900 and "overlay_view_width" in [d["rule"] for d in done]
    # tracks that disagree, or a view that has its own width: left alone
    mixed = {"alignment": "overlay", "tracks": [{"mark": "bar", "width": 900}, {"mark": "brush", "width": 600}]}
    assert "overlay_view_width" not in [d["rule"] for d in repair({"views": [mixed]})[1]]
    own = {"alignment": "overlay", "width": 800, "tracks": [{"mark": "bar", "width": 900}]}
    assert repair({"views": [own]})[0]["views"][0]["width"] == 800
