from dataclasses import dataclass


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    difficulty: str
    prompt: str
    expected_dims_mm: tuple[float, float, float]
    gt_script: str


BENCHMARK_CASES: dict[str, BenchmarkCase] = {
    "l_bracket": BenchmarkCase(
        case_id="l_bracket",
        difficulty="easy",
        prompt=(
            "Create an L-shaped mounting bracket: 60mm base, 50mm vertical wall, "
            "30mm wide, 6mm thick, with two 6mm mounting holes on the horizontal "
            "base and a 4mm fillet on the inner corner."
        ),
        expected_dims_mm=(60.0, 30.0, 50.0),
        gt_script="""import cadquery as cq

base_length = 60.0
wall_height = 50.0
width = 30.0
thickness = 6.0
inner_fillet = 4.0
hole_diameter = 6.0
hole_positions = [(24.0, 0.0), (46.0, 0.0)]

profile_points = [
    (0.0, 0.0),
    (base_length, 0.0),
    (base_length, thickness),
    (thickness, thickness),
    (thickness, wall_height),
    (0.0, wall_height),
]

bracket = (
    cq.Workplane("XZ")
    .polyline(profile_points)
    .close()
    .extrude(width / 2.0, both=True)
    .edges(cq.selectors.NearestToPointSelector((thickness, 0.0, thickness)))
    .fillet(inner_fillet)
)

holes = (
    cq.Workplane("XY")
    .pushPoints(hole_positions)
    .circle(hole_diameter / 2.0)
    .extrude(thickness)
)

result = bracket.cut(holes)
cq.exporters.export(result, "output.stl")
cq.exporters.export(result, "output.step")
""",
    ),
    "bolt_flange": BenchmarkCase(
        case_id="bolt_flange",
        difficulty="easy-medium",
        prompt=(
            "Create a circular pipe flange: 80mm outer diameter, 10mm thick base "
            "plate, 30mm center through-hole, and four 8mm bolt holes evenly spaced "
            "on a 60mm bolt circle diameter."
        ),
        expected_dims_mm=(80.0, 80.0, 10.0),
        gt_script="""import cadquery as cq

result = (
    cq.Workplane("XY")
    .circle(40.0)
    .extrude(10.0)
    .faces(">Z")
    .workplane()
    .hole(30.0)
    .faces(">Z")
    .workplane()
    .polarArray(30.0, 0, 360, 4)
    .hole(8.0)
)
cq.exporters.export(result, "output.stl")
cq.exporters.export(result, "output.step")
""",
    ),
    "sensor_box": BenchmarkCase(
        case_id="sensor_box",
        difficulty="medium",
        prompt=(
            "Create an open-top rectangular electronics enclosure: 70mm long, "
            "50mm wide, 25mm tall, 3mm wall and floor thickness, 4mm outer vertical "
            "corner fillets, and a 10mm circular cable hole centered on one short wall."
        ),
        expected_dims_mm=(70.0, 50.0, 25.0),
        gt_script="""import cadquery as cq

box = (
    cq.Workplane("XY")
    .box(70.0, 50.0, 25.0, centered=(True, True, False))
    .edges("|Z")
    .fillet(4.0)
    .faces(">Z")
    .shell(-3.0)
)

cable_hole = (
    cq.Workplane("YZ")
    .workplane(offset=35.0)
    .center(0.0, 12.5)
    .circle(5.0)
    .extrude(-10.0)
)

result = box.cut(cable_hole)
cq.exporters.export(result, "output.stl")
cq.exporters.export(result, "output.step")
""",
    ),
    "stepped_shaft_collar": BenchmarkCase(
        case_id="stepped_shaft_collar",
        difficulty="medium-hard",
        prompt=(
            "Create a stepped shaft collar: 50mm outer diameter base flange that is "
            "8mm tall, topped with a coaxial 30mm outer diameter cylindrical boss that "
            "is 14mm tall (22mm total height), a 14mm diameter central through-bore, "
            "and a single 5mm radial set-screw hole through the side wall of the upper "
            "boss centered at 15mm above the bottom face."
        ),
        expected_dims_mm=(50.0, 50.0, 22.0),
        gt_script="""import cadquery as cq

body = (
    cq.Workplane("XY")
    .circle(25.0)
    .extrude(8.0)
    .faces(">Z")
    .workplane()
    .circle(15.0)
    .extrude(14.0)
    .faces(">Z")
    .workplane()
    .hole(14.0)
)

set_screw = (
    cq.Workplane("YZ")
    .workplane(offset=16.0)
    .center(0.0, 15.0)
    .circle(2.5)
    .extrude(-16.0)
)

result = body.cut(set_screw)
cq.exporters.export(result, "output.stl")
cq.exporters.export(result, "output.step")
""",
    ),
    "clevis_mount": BenchmarkCase(
        case_id="clevis_mount",
        difficulty="hard",
        prompt=(
            "Create a U-shaped clevis mount: 60mm long, 36mm wide, 6mm thick "
            "rectangular base plate, with two parallel vertical ears rising 26mm above "
            "the base (32mm total height). Each ear is 6mm thick, 36mm wide, flush "
            "with the opposite 36mm short edges of the base, has 8mm fillets on both "
            "top outer edges, and has a coaxial 10mm diameter through-hole centered "
            "along the width at 19mm above the bottom face."
        ),
        expected_dims_mm=(60.0, 36.0, 32.0),
        gt_script="""import cadquery as cq

base = cq.Workplane("XY").box(60.0, 36.0, 6.0, centered=(True, True, False))
left_ear = (
    cq.Workplane("XY")
    .workplane(offset=6.0)
    .center(-27.0, 0.0)
    .box(6.0, 36.0, 26.0, centered=(True, True, False))
)
right_ear = (
    cq.Workplane("XY")
    .workplane(offset=6.0)
    .center(27.0, 0.0)
    .box(6.0, 36.0, 26.0, centered=(True, True, False))
)

body = base.union(left_ear).union(right_ear).edges(">Z and |X").fillet(8.0)

pin_hole = (
    cq.Workplane("YZ")
    .workplane(offset=-35.0)
    .center(0.0, 19.0)
    .circle(5.0)
    .extrude(70.0)
)

result = body.cut(pin_hole)
cq.exporters.export(result, "output.stl")
cq.exporters.export(result, "output.step")
""",
    ),
}