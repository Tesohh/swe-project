// A1 project poster. Text: text.json. Numbers: ml/hf/MODEL_CARD.md
#import "style.typ": *
#import "arrows.typ": *
#import "results.typ": results

#let t = json("text.json")
// optional data, build.py passes the paths with --input
#let sim = if "sim" in sys.inputs { json(sys.inputs.sim) } else { none }
#let vec = if "vec" in sys.inputs { json(sys.inputs.vec) } else { none }
#let show-results = "results" in sys.inputs

// placeholders and names are not counted as poster words
#let project = "PROJECT NAME"
#let names = ("Simone Tesini", "Francesco DeCarlo")

#set page(width: 594mm, height: 841mm, margin: 0mm, fill: paper)
#set text(font: ("Inter", "DejaVu Sans"), size: body, fill: navy)
#set par(leading: 0.5em)

#let inner = 25mm
#let gap = 14mm
#let radius = 8mm

// white card with a soft shadow, height is fixed
#let card(height, inset: 14mm, fill: white, body) = layout(size => {
  let w = size.width
  block(width: w, height: height, {
    for i in range(0, 5) {
      let grow = i * 1.6mm
      place(top + left, dx: -grow, dy: 2.5mm - grow, rect(
        width: w + 2 * grow, height: height + 2 * grow, radius: radius + grow,
        fill: rgb(60, 20, 110, 12), stroke: none))
    }
    block(width: w, height: height, fill: fill, radius: radius, inset: inset, body)
  })
})

// header
#block(width: 100%, fill: gradient.linear(purple-soft, purple-mid, angle: 15deg), inset: (x: inner, top: 20mm, bottom: 18mm), {
  grid(columns: (1fr, auto), align: (left + horizon, right + horizon),
    text(size: 120pt, weight: "bold", tracking: -1.5pt, project),
    text(size: 40pt, weight: "semibold", names.join(linebreak())),
  )
  v(5mm)
  box(fill: white.transparentize(25%), radius: 30mm, inset: (x: 14mm, y: 6mm), text(size: 44pt, weight: "medium", t.question))
})
#rect(width: 100%, height: 4mm, fill: purple, stroke: none)

// one output of the tagger: small arrow, then a pill with a colored dot
#let output(label, tone: purple, tint: purple-soft, strong: false) = grid(columns: (18mm, 1fr), align: horizon, column-gutter: 2mm,
  arrow-right(w: 16mm, h: 10mm, fill: tone),
  block(width: 100%, height: 42mm, fill: if strong { tone } else { tint.transparentize(40%) }, radius: 21mm, inset: (x: 10mm),
    align(horizon + left, grid(columns: (11mm, 1fr), column-gutter: 5mm, align: horizon,
      circle(radius: 4.5mm, fill: if strong { white } else { tone }),
      text(size: if strong { 28pt } else { 30pt }, weight: "bold", fill: if strong { white } else { navy }, label)))),
)

#let pipeline = card(505mm, inset: 16mm, {
  align(left, stack(spacing: 5mm,
    box(clip: true, radius: 6mm, stroke: 0.6mm + purple-soft, image("assets/spectrogram.png", width: 238mm, height: 150mm, fit: "stretch")),
    text(size: 30pt, weight: "bold", t.flow.spec),
    pad(left: 34mm, arrow-down(w: 16mm, h: 30mm, fill: purple)),
    grid(columns: (72mm, 1fr), column-gutter: 4mm, align: top,
      block(width: 100%, height: 5 * 42mm + 4 * 9mm, radius: 8mm,
        fill: gradient.linear(purple-dark, navy, angle: 90deg),
        align(center + horizon, text(size: 40pt, weight: "bold", fill: white, t.flow.tagger))),
      stack(spacing: 9mm,
        output(t.flow.genre), output(t.flow.mood), output(t.flow.energy), output(t.flow.music),
        output(t.flow.vector, tone: pink, strong: true)),
    ),
  ))
})

#let signed(x) = (if x < 0 { "-" } else { "" }) + fmt2(calc.abs(x))

// 2D view of three song vectors: real data (vec) or the schematic of the sketch
#let vector-view = {
  let real = vec != none
  let songs = if real {
    (
      (name: vec.a.artist, x: vec.a.x, y: vec.a.y, cos: none),
      (name: vec.b.artist, x: vec.b.x, y: vec.b.y, cos: vec.b.cos),
      (name: vec.c.artist, x: vec.c.x, y: vec.c.y, cos: vec.c.cos),
    )
  } else {
    (
      (name: t.vec_labels.a, x: 0.5, y: 0.86, cos: none),
      (name: t.vec_labels.b, x: 0.82, y: 0.57, cos: none),
      (name: t.vec_labels.c, x: -0.4, y: -0.92, cos: none),
    )
  }
  let w = 236mm
  let h = 395mm
  let cx = w / 2
  let cy = h / 2
  let r = 86mm
  let lw = 100mm
  block(width: w, height: h, {
    // dotted grid, unit circle, axes
    for k in range(-4, 5) {
      place(top + left, line(start: (cx + k * 25mm, 0mm), end: (cx + k * 25mm, h), stroke: (paint: purple-soft, thickness: 0.5mm, dash: "dotted")))
      place(top + left, line(start: (0mm, cy + k * 25mm), end: (w, cy + k * 25mm), stroke: (paint: purple-soft, thickness: 0.5mm, dash: "dotted")))
    }
    place(top + left, dx: cx - r, dy: cy - r, circle(radius: r, stroke: (paint: purple-mid, thickness: 0.6mm, dash: "dashed")))
    place(top + left, line(start: (0mm, cy), end: (w, cy), stroke: 0.8mm + mute))
    place(top + left, line(start: (cx, 0mm), end: (cx, h), stroke: 0.8mm + mute))
    let unit(s) = {
      let len = calc.sqrt(s.x * s.x + s.y * s.y)
      (s.x / len, -s.y / len)  // page y points down
    }
    let dirs = songs.map(unit)
    // angle between A and B
    let ta = calc.atan2(dirs.at(0).at(0), dirs.at(0).at(1)).rad()
    let tb = calc.atan2(dirs.at(1).at(0), dirs.at(1).at(1)).rad()
    let dt = tb - ta
    if dt > calc.pi { dt -= 2 * calc.pi }
    if dt < -calc.pi { dt += 2 * calc.pi }
    let steps = 14
    for k in range(0, steps) {
      let a0 = ta + dt * k / steps
      let a1 = ta + dt * (k + 1) / steps
      place(top + left, line(
        start: (cx + 30mm * calc.cos(a0), cy + 30mm * calc.sin(a0)),
        end: (cx + 30mm * calc.cos(a1), cy + 30mm * calc.sin(a1)),
        stroke: (paint: pink, thickness: 1.4mm, cap: "round")))
    }
    // A and B point the same way: push their labels to opposite sides of the pair
    let close = dirs.at(0).at(0) * dirs.at(1).at(0) + dirs.at(0).at(1) * dirs.at(1).at(1) > 0.9
    let normal(i) = {
      let (ux, uy) = dirs.at(i)
      if i < 2 and close {
        let (vx, vy) = dirs.at(1 - i)
        let (px, py) = (-uy, ux)
        let sign = if px * vx + py * vy > 0 { -1 } else { 1 }
        (sign * px, sign * py)
      } else { (ux, uy) }
    }
    for (i, s) in songs.enumerate() {
      let (ux, uy) = dirs.at(i)
      let tx = cx + ux * r
      let ty = cy + uy * r
      let back = 15mm
      let side = 7.5mm
      place(top + left, line(start: (cx, cy), end: (tx - ux * back * 0.6, ty - uy * back * 0.6), stroke: (paint: navy, thickness: 2mm, cap: "round")))
      place(top + left, polygon(fill: navy,
        (tx, ty),
        (tx - ux * back - uy * side, ty - uy * back + ux * side),
        (tx - ux * back + uy * side, ty - uy * back - ux * side),
      ))
      let (nx, ny) = normal(i)
      let ax = tx + nx * 12mm
      let ay = ty + ny * 12mm
      let to-right = nx >= 0 and ax + lw <= w
      let lx = if to-right { ax } else { calc.max(ax - lw, 0mm) }
      let ly = calc.min(calc.max(ay - 12mm + ny * 12mm, 0mm), h - 34mm)
      place(top + left, dx: lx, dy: ly, box(width: lw, align(if to-right { left } else { right }, stack(spacing: 2mm,
        box(fill: pink, radius: 10mm, inset: (x: 6mm, y: 2.5mm), text(size: 28pt, weight: "bold", fill: white, s.name)),
        if s.cos != none { box(fill: white, stroke: 0.5mm + pink, radius: 10mm, inset: (x: 4mm, y: 1.5mm), text(size: 26pt, weight: "bold", signed(s.cos))) },
      ))))
    }
  })
}

#let vector-card = card(505mm, inset: 12mm, stack(spacing: 6mm,
  text(size: 32pt, weight: "bold", t.vec_h),
  vector-view,
  text(size: 26pt, fill: mute, if vec != none { t.vec_cap_real } else { t.vec_cap_schematic }),
))

// top row: audio, description, weights QR
#v(16mm)
#block(width: 100%, inset: (x: inner), {
  grid(columns: (80mm, 1fr, 125mm), column-gutter: gap, align: horizon,
    align(center, stack(spacing: 3mm,
      circle(radius: 28mm, fill: gradient.linear(purple-mid, purple, angle: 45deg),
        align(center + horizon, text(font: "DejaVu Sans", size: 80pt, fill: white, "\u{266A}"))),
      text(size: 30pt, weight: "bold", t.flow.audio))),
    card(90mm, inset: (x: 14mm), align(horizon + left, stack(spacing: 6mm,
      ..t.desc.map(line => grid(columns: (9mm, 1fr), align: horizon, circle(radius: 2.6mm, fill: purple), text(size: 32pt, line)))))),
    card(90mm, inset: 12mm, grid(columns: (auto, 1fr), column-gutter: 5mm, align: horizon,
      image("assets/qr_model.svg", width: 58mm),
      stack(spacing: 3mm, text(size: 28pt, weight: "bold", t.weights), rotate(180deg, arrow-right(w: 22mm, h: 12mm, fill: pink))))),
  )
  v(gap + 2mm)
  grid(columns: (270mm, 1fr), column-gutter: gap, align: top,
    pipeline,
    vector-card,
  )
  if show-results {
    v(8mm)
    results(t.results, sim)
  }
})

// sources, bottom left
#place(bottom + left, dx: inner, dy: -14mm, text(size: 24pt, fill: mute)[Sources: Gong et al., AST, Interspeech 2021. Bogdanov et al., MTG-Jamendo dataset, 2019.])
