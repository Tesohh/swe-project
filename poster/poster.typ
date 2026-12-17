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

// header
#block(width: 100%, fill: purple, inset: (x: inner, top: 14mm, bottom: 12mm), {
  grid(columns: (1fr, auto), align: (left + horizon, right + horizon),
    text(size: 96pt, weight: "bold", tracking: -1pt, project),
    text(size: 36pt, weight: "bold", names.join(linebreak())),
  )
  v(-2mm)
  text(size: 44pt, t.question)
})

#let outline = 0.9mm + navy

// one output of the tagger: arrow plus label
#let output(label, strong: false) = block(height: 22mm, width: 100%,
  grid(columns: (26mm, 1fr), align: horizon + left,
    arrow-right(w: 22mm, h: 12mm, fill: if strong { pink } else { navy }),
    text(size: 32pt, weight: "bold", fill: if strong { pink } else { navy }, label),
  ))

// tagger pipeline, left column
#let pipeline = stack(spacing: 4mm,
  pad(left: 30mm, arrow-down(w: 16mm, h: 22mm)),
  block(width: 100%, {
    image("assets/spectrogram.png", width: 90mm, height: 90mm, fit: "stretch")
    v(1mm)
    text(size: 30pt, weight: "bold", t.flow.spec)
  }),
  pad(left: 30mm, arrow-down(w: 16mm, h: 22mm)),
  grid(columns: (92mm, 1fr), column-gutter: 4mm, align: top,
    block(width: 100%, height: 110mm, fill: navy, radius: 4mm, stroke: outline,
      align(center + horizon, text(size: 38pt, weight: "bold", fill: white, t.flow.tagger))),
    stack(output(t.flow.genre), output(t.flow.mood), output(t.flow.energy), output(t.flow.music), output(t.flow.vector, strong: true)),
  ),
)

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
  let w = 275mm
  let h = 205mm
  let cx = w / 2
  let cy = h / 2
  let r = 64mm
  block(width: w, height: h, fill: white, radius: 6mm, stroke: outline, {
    // axes
    place(top + left, line(start: (10mm, cy), end: (w - 10mm, cy), stroke: 0.7mm + mute))
    place(top + left, line(start: (cx, 10mm), end: (cx, h - 10mm), stroke: 0.7mm + mute))
    let unit(s) = {
      let len = calc.sqrt(s.x * s.x + s.y * s.y)
      (s.x / len, -s.y / len)  // page y points down
    }
    let dirs = songs.map(unit)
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
      let back = 13mm
      let side = 6.5mm
      place(top + left, line(start: (cx, cy), end: (tx - ux * back * 0.5, ty - uy * back * 0.5), stroke: 1.8mm + navy))
      place(top + left, polygon(fill: navy,
        (tx, ty),
        (tx - ux * back - uy * side, ty - uy * back + ux * side),
        (tx - ux * back + uy * side, ty - uy * back - ux * side),
      ))
      let (nx, ny) = normal(i)
      let ax = tx + nx * 12mm
      let ay = ty + ny * 12mm
      let to-right = nx >= 0 and ax + 80mm <= w
      let lx = if to-right { ax } else { calc.max(ax - 80mm, 3mm) }
      let ly = calc.min(calc.max(ay - 11mm + ny * 10mm, 3mm), h - 28mm)
      place(top + left, dx: lx, dy: ly, box(width: 80mm, align(if to-right { left } else { right }, {
        text(size: 30pt, weight: "bold", fill: pink, s.name)
        if s.cos != none { linebreak(); text(size: 26pt, fill: navy, signed(s.cos)) }
      })))
    }
  })
}

// top row: audio icon, description, weights QR
#v(10mm)
#block(width: 100%, inset: (x: inner), {
  grid(columns: (82mm, 1fr, 112mm), column-gutter: 12mm, align: horizon,
    align(center, stack(spacing: 1mm,
      text(font: "DejaVu Sans", size: 80pt, "\u{266A}"),
      text(size: 30pt, weight: "bold", t.flow.audio))),
    block(width: 100%, height: 56mm, fill: white, radius: 4mm, stroke: outline, inset: (x: 10mm),
      align(horizon + left, stack(spacing: 3mm, ..t.desc.map(line => text(size: 30pt, line))))),
    block(width: 100%, height: 56mm, fill: white, radius: 4mm, stroke: outline, inset: 5mm,
      grid(columns: (1fr, auto), column-gutter: 4mm, align: horizon,
        image("assets/qr_model.svg", width: 38mm),
        text(size: 26pt, weight: "bold", t.weights))),
  )
  v(2mm)
  grid(columns: (255mm, 1fr), column-gutter: 14mm, align: top,
    pipeline,
    stack(spacing: 4mm,
      heading-box(t.vec_h),
      vector-view,
      caption(if vec != none { t.vec_cap_real } else { t.vec_cap_schematic }),
    ),
  )
  if show-results {
    v(8mm)
    results(t.results, sim)
  }
})

// sources, bottom left
#place(bottom + left, dx: inner, dy: -14mm, text(size: 24pt, fill: mute)[Sources: Gong et al., AST, Interspeech 2021. Bogdanov et al., MTG-Jamendo dataset, 2019.])
