"""Render a quality score, grade scale, and metrics table as an SVG."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from os import PathLike
from typing import Final, Literal, cast

import svgwrite

log = logging.getLogger(__name__)

Coordinates = Sequence[Sequence[float]]
MetricValue = str | float
SVGFilename = str | PathLike[str]

MARKS: Final[list[str]] = ["A+++", "A++", "A+", "A", "B", "C", "D", "E", "F"]


def color(marks: Sequence[str], index: int) -> str:
    """Return the SVG fill style for a mark on the green-to-red scale.

    Parameters:
        marks: Grades ordered from highest to lowest.
        index: Zero-based position of the grade to color.

    """
    steps_of_color = int(256 / len(marks) * 2) - 1
    index_of_yellow_label = int(len(marks) / 2)

    if index < index_of_yellow_label:
        r = abs(0 - index) * steps_of_color
        g = 255
        return f"fill:rgb({r} {g} 0);"

    elif index > index_of_yellow_label:
        g = 255 - abs(index_of_yellow_label - index) * steps_of_color
        r = 255
        return f"fill:rgb({r} {g} 0);"
    return "fill:rgb(255 255 0);"  # yellow label


def generate_labels(
    height: float,
    width: float,
    marks: Sequence[str],
    index: int,
    container_px: float = 0,
    container_py: float = 0,
) -> tuple[Element, float]:
    """Build the grade scale and its selected-grade pointer.

    Parameters:
        height: Height used to lay out the grade bars.
        width: Distance from the start of the bars to the end of the pointer.
        marks: Grades ordered from highest to lowest.
        index: Zero-based position of the selected grade.
        container_px: Horizontal offset for the scale.
        container_py: Vertical offset for the scale.

    Returns:
        The scale's container and the bottom edge in its local coordinates.

    """
    steps_of_width = width / (2 * len(marks))  # first label has half of width
    steps_of_height = height / (2 * len(marks) - 1)
    height_of_labels = steps_of_height - height / 100

    container = Element([(container_px, container_py)], "container", "")

    for i in range(len(marks)):
        points = [
            [0, 0 + i * steps_of_height],
            [width / 4 + i * steps_of_width, 0 + i * steps_of_height],
            [
                width / 4 + i * steps_of_width + width / 33,
                height_of_labels / 2 + i * steps_of_height,
            ],
            [width / 4 + i * steps_of_width, height_of_labels + i * steps_of_height],
            [0, height_of_labels + i * steps_of_height],
            [0, 0 + i * steps_of_height],
        ]
        polygon = Element(
            points, "polygon", style=color(marks, i) + "stroke:black;stroke-width:2;"
        )

        text = Element(
            [(width / 20, height_of_labels / 2 + i * steps_of_height + 5)],
            "text",
            "",
            text=marks[i],
        )
        container.add(polygon)
        container.add(text)

    pointer_points = [
        [width / 4 + index * steps_of_width + width / 33 * 3, steps_of_height * index],
        [
            width / 4 + index * steps_of_width + width / 33 * 2,
            steps_of_height * index + height_of_labels / 2,
        ],
        [
            width / 4 + index * steps_of_width + width / 33 * 3,
            steps_of_height * index + height_of_labels,
        ],
        [width, steps_of_height * index + height_of_labels],
        [width, steps_of_height * index],
    ]

    container.add(Element(pointer_points, "polygon", style="fill:black;"))

    container.add(
        Element(
            [
                (
                    width / 4
                    + index * steps_of_width
                    + width / 33 * 2
                    + (width - width / 4 + index * steps_of_width + width / 33) / 25,
                    steps_of_height * index + height_of_labels / 2 + 5,
                )
            ],
            "text",
            "white",
            text=marks[index],
        )
    )

    ymax = height_of_labels + (len(marks) - 1) * steps_of_height
    return container, ymax


class RootElement:
    """Own the top-level elements and write them to an SVG file."""

    id = 0

    def __init__(
        self,
        x: float = 1000,
        y: float = 1000,
        constructor: Callable[[SVGFilename, tuple[str, str]], svgwrite.Drawing] = (
            svgwrite.Drawing
        ),
        filename: SVGFilename = "labels.svg",
    ) -> None:
        """Initialize the root of a square SVG canvas.

        Parameters:
            x: Horizontal coordinate stored on the root element.
            y: Canvas side length in points, also stored on the root element.
            constructor: Factory that accepts a filename and canvas size.
            filename: Destination for the rendered SVG.

        """
        self.constructor = constructor
        self.x = x
        self.y = y
        self.points: Coordinates = [(x, y)]

        self.elements: list[Element] = []
        self.type = "svg"
        self.filename = filename
        self.id = 1 + RootElement.id
        RootElement.id += 1

    def __getitem__(self, item: int) -> Element:
        """Return the child at the given index."""
        return self.elements[item]

    def append(self, element: Element) -> None:
        """Append a child to the draw order."""
        self.elements.append(element)

    def add(self, element: Element) -> None:
        """Append a child and set its parent for coordinate translation."""
        self.append(element)
        element.parent_element = self

    def build(self) -> None:
        """Paint the background, draw the children in order, and save the SVG."""
        dwg = self.constructor(self.filename, (f"{self.y}pt", f"{self.y}pt"))
        dwg.add(dwg.rect(insert=(0, 0), size=("100%", "100%"), fill="white"))

        for element in self.elements:
            element.build(dwg)
        dwg.save()

    def __str__(self) -> str:
        """Return the element ID, coordinates, and children for inspection."""
        return f"id: {self.id} size: {self.points} elements: {self.elements}"


class Element(RootElement):
    """A polygon, text label, or container positioned in an SVG drawing."""

    def __init__(
        self,
        points: Coordinates,
        type_of_element: Literal["polygon", "text", "container"],
        style: str,
        relative: bool = True,
        text: str | None = None,
        parent_element: RootElement | None = None,
    ) -> None:
        """Set geometry, rendering style, and the coordinate system.

        Parameters:
            points: Polygon vertices or the anchor for text or children.
            type_of_element: SVG content represented by this element.
            style: CSS for a polygon or a fill color for text.
            relative: Whether the coordinates are relative to the parent.
            text: Content for a text element.
            parent_element: Parent supplying the coordinate offset.

        """
        self.type: str = type_of_element
        self.elements = []
        self.parent_element = parent_element
        self.points = points
        self.relative = relative
        self.style = style
        self.text = text
        RootElement.id += 1
        self.id = RootElement.id

    def compute_xmin_ymin(self) -> tuple[float, float]:
        """Return the parent's origin used to offset relative coordinates."""
        assert self.parent_element is not None
        xmin = self.parent_element.points[0][0]
        ymin = self.parent_element.points[0][1]

        for x, y in self.parent_element.points:
            xmin = min(xmin, x)
            ymin = min(ymin, y)
        return xmin, ymin

    def count_real_x_y(self) -> None:
        """Translate relative points to canvas coordinates in place."""
        if not self.relative:
            return
        assert self.parent_element is not None
        if self.parent_element.type == "svg":
            xmin: float = 0
            ymin: float = 0
        else:
            xmin, ymin = self.compute_xmin_ymin()
        points = [(x + xmin, y + ymin) for x, y in self.points]
        self.points = points
        self.relative = False

    def build_elements(self, dwg: svgwrite.Drawing) -> None:
        """Render the children onto the existing drawing in order."""
        for element in self.elements:
            element.build(dwg)

    # Child elements render into the drawing that the root creates.
    def build(self, dwg: svgwrite.Drawing) -> None:  # type: ignore[override]
        """Translate the geometry and render the element and its children."""
        self.count_real_x_y()
        if self.type == "polygon":
            dwg.add(svgwrite.shapes.Polygon(points=self.points, style=self.style))
        elif self.type == "text":
            dwg.add(
                svgwrite.text.Text(
                    self.text, (self.points[0][0], self.points[0][1]), fill=self.style
                )
            )

        self.build_elements(dwg)

    def __len__(self) -> int:
        """Return the number of immediate children."""
        return len(self.elements)


class Table(Element):
    """Draw quality metrics in an ordered, two-column table."""

    def __init__(
        self,
        points: Coordinates,
        length_of_row: float,
        length_of_column: float,
        padding: float = 5,
        stroke_width: float = 2,
        parent_element: RootElement | None = None,
        relative: bool = True,
    ) -> None:
        """Set the table anchor, cell dimensions, and border width.

        Parameters:
            points: Coordinates whose first point anchors the table.
            length_of_row: Height of each row.
            length_of_column: Width of each column.
            padding: Stored padding value in canvas units.
            stroke_width: Width of the cell borders.
            parent_element: Parent supplying the coordinate offset.
            relative: Whether the coordinates are relative to the parent.

        """
        # Tables hold rows by metric name in the inherited elements attribute.
        self.elements: dict[str, MetricValue] = {}  # type: ignore[assignment]
        self.points = points
        self.length_of_row = length_of_row
        self.length_of_column = length_of_column
        self.padding = padding
        self.type = "table"
        self.stroke_width = stroke_width
        self.parent_element = parent_element
        self.relative = relative
        self.type_of_element = "table"
        self.id = 1 + RootElement.id
        RootElement.id += 1

    def build(self, dwg: svgwrite.Drawing) -> None:  # type: ignore[override]
        """Draw each metric name, score, and pair of cell borders."""
        self.count_real_x_y()

        for counter, (parameter, score) in enumerate(self.elements.items()):
            parameter_text = svgwrite.text.Text(
                parameter,
                (
                    self.points[0][0] + 0.1 * self.length_of_column,
                    self.points[0][1] + (0.5 + counter) * self.length_of_row + 5,
                ),
            )

            score_text = svgwrite.text.Text(
                score,
                (
                    self.points[0][0] + 1.1 * self.length_of_column,
                    self.points[0][1] + (0.5 + counter) * self.length_of_row + 5,
                ),
            )

            x = self.points[0][0]
            y = self.points[0][1]
            points = [
                (x, y + counter * self.length_of_row),
                (x + self.length_of_column, y + counter * self.length_of_row),
                (x + self.length_of_column, y + (counter + 1) * self.length_of_row),
                (x, y + (counter + 1) * self.length_of_row),
                (x, y + counter * self.length_of_row),
            ]
            first_column = svgwrite.shapes.Polygon(
                points,
                style=f"fill:none; stroke:black;stroke-width:{self.stroke_width};",
            )

            points = [
                (x + self.length_of_column, y + counter * self.length_of_row),
                (x + self.length_of_column * 2, y + counter * self.length_of_row),
                (x + self.length_of_column * 2, y + (counter + 1) * self.length_of_row),
                (x + self.length_of_column, y + (counter + 1) * self.length_of_row),
                (x + self.length_of_column, y + counter * self.length_of_row),
            ]

            second_column = svgwrite.shapes.Polygon(
                points,
                style=f"fill:none; stroke:black;stroke-width:{self.stroke_width};",
            )

            dwg.add(parameter_text)
            dwg.add(score_text)
            dwg.add(first_column)
            dwg.add(second_column)


def percentage_to_mark(percentage: float) -> str:
    """Return the highest grade whose threshold the percentage meets."""
    thresholds = {
        99: "A+++",
        97: "A++",
        95: "A+",
        90: "A",
        80: "B",
        70: "C",
        60: "D",
        50: "E",
        40: "F",
    }
    for threshold, mark in thresholds.items():
        if percentage >= threshold:
            return mark
    return "F"


def weight_pp(perc: float) -> float:
    """Apply a stronger penalty to lower percentages."""
    if perc > 75.0:
        return perc
    elif perc > 50.0:
        return perc * 0.75
    else:
        return perc * 0.5


def perc(part: float, total: float) -> float:
    """Divide a count by a nonzero total and weight the resulting percentage."""
    return weight_pp(100.0 * part / total)


def calculate_overall_percentage(pp: Sequence[float]) -> float:
    """Return the arithmetic mean of a nonempty sequence of percentages."""
    return sum(pp) / len(pp)


def format_mark_percentage(mark: str, pp: MetricValue) -> str:
    """Format a grade and whole-number percentage, or return ``N/A``."""
    if mark == "N/A":
        return "N/A"
    else:
        return f"{mark}  ({int(pp)}%)"


def generate_quality_label(
    filename: SVGFilename, results: Mapping[str, MetricValue]
) -> None:
    """Write the overall grade and supplied metrics to an SVG file.

    Parameters:
        filename: Destination for the rendered SVG.
        results: A numeric ``overall_perc`` and any additional table rows in
            display order. Explicit ``Score`` and ``Overall`` rows override
            their computed table values.

    """
    overall_perc = cast(float, results["overall_perc"])
    overall_mark = percentage_to_mark(overall_perc)
    overall_mark_index = MARKS.index(overall_mark)

    drawing = RootElement(filename=filename)

    container, ymax = generate_labels(500, 500, MARKS, overall_mark_index, 50, 50)

    rows = {
        "Score": f"{int(overall_perc)} / 100",
        "Overall": overall_mark,
        **results,
    }
    del rows["overall_perc"]

    table = Table([(0, ymax + 50)], 50, 250)
    table.elements = rows

    container.add(table)
    drawing.add(container)
    drawing.build()


def main() -> None:
    """Write an example quality label to ``foo.svg``."""
    logging.basicConfig(level=logging.DEBUG)
    generate_quality_label(
        "foo.svg", {"overall_perc": 90, "foo": "FOO", "bar": "BAR", "baz": "BAZ"}
    )


if __name__ == "__main__":
    main()
