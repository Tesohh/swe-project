// arrow shapes
#import "style.typ": *

#let arrow = box(width: 14mm, height: 30mm, polygon(
  fill: blue, (0mm, 8mm), (12mm, 8mm), (12mm, 0mm), (22mm, 15mm), (12mm, 30mm), (12mm, 22mm), (0mm, 22mm),
))

// down arrow, w wide and h tall
#let arrow-down(w: 14mm, h: 20mm, fill: navy) = box(width: w, height: h, polygon(
  fill: fill, (w * 0.3, 0mm), (w * 0.7, 0mm), (w * 0.7, h * 0.55), (w, h * 0.55), (w * 0.5, h), (0mm, h * 0.55), (w * 0.3, h * 0.55),
))

// right arrow, w wide and h tall
#let arrow-right(w: 22mm, h: 12mm, fill: navy) = box(width: w, height: h, polygon(
  fill: fill, (0mm, h * 0.3), (w * 0.55, h * 0.3), (w * 0.55, 0mm), (w, h * 0.5), (w * 0.55, h), (w * 0.55, h * 0.7), (0mm, h * 0.7),
))
