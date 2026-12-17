// A1 project poster. Text: text.json. Numbers: ml/hf/MODEL_CARD.md
#let t = json("text.json")

#let blue = rgb("#0080E6")
#let navy = rgb("#10203A")
#let paper = rgb("#F4F6FA")
#let amber = rgb("#F5A524")
#let mute = rgb("#5B6779")
#let body = 30pt

// placeholders: names and course line go here, they are not counted as poster words
#let team = "Team: Name 1, Name 2, Name 3, Name 4"
#let course = "Coding Capstone, unibz"

#set page(width: 594mm, height: 841mm, margin: 0mm, fill: paper)
#set text(font: ("Inter", "DejaVu Sans"), size: body, fill: navy)
#set par(leading: 0.55em)

#let heading-box(msg) = text(size: 40pt, weight: "bold", fill: navy, msg)
#let caption(msg) = text(size: 26pt, fill: mute, msg)

#let fmt2(x) = {
  let c = int(calc.round(x * 100))
  if c >= 100 { "1.00" } else if c < 10 { "0.0" + str(c) } else { "0." + str(c) }
}

#let arrow = box(width: 22mm, height: 30mm, polygon(
  fill: blue, (0mm, 8mm), (12mm, 8mm), (12mm, 0mm), (22mm, 15mm), (12mm, 30mm), (12mm, 22mm), (0mm, 22mm),
))

#let node(label, sub: none, fill: white, ink: navy, h: 22mm) = block(
  width: 100%, height: h, fill: fill, radius: 5mm, inset: (x: 8mm), stroke: none,
  align(horizon + left, {
    text(size: 30pt, weight: "bold", fill: ink, label)
    if sub != none { linebreak(); text(size: 26pt, fill: ink.transparentize(15%), sub) }
  }),
)

// header
#block(width: 100%, fill: blue, inset: (x: 25mm, top: 12mm, bottom: 9mm), {
  text(size: 100pt, weight: "bold", fill: white, tracking: -1pt, t.title)
  v(-8mm)
  text(size: 48pt, fill: white, t.question)
  v(-1mm)
  text(size: 26pt, fill: white, [#team #h(8mm) #course])
})

#block(width: 100%, inset: (x: 25mm, top: 10mm, bottom: 20mm), {
  // warum
  grid(columns: (auto, 1fr), column-gutter: 14mm, align: horizon,
    heading-box(t.why_h),
    text(size: body, t.why),
  )
  v(9mm)

  // wie: hero graphic
  heading-box(t.g1_h)
  v(6mm)
  block(width: 100%, height: 154mm, fill: white, radius: 8mm, inset: 12mm, {
    grid(columns: (80mm, 22mm, 104mm, 22mm, 1fr), align: horizon, column-gutter: 4mm,
      stack(spacing: 5mm,
        image("assets/spectrogram.png", width: 80mm, height: 80mm, fit: "stretch"),
        text(size: 30pt, weight: "bold", t.nodes.spec),
      ),
      arrow,
      block(width: 100%, height: 112mm, fill: navy, radius: 6mm, inset: 8mm,
        align(center + horizon, {
          text(size: 36pt, weight: "bold", fill: white, t.nodes.trunk)
          linebreak()
          text(size: 28pt, fill: white.transparentize(15%), t.nodes.trunk_sub)
        })),
      arrow,
      stack(spacing: 5mm,
        node(t.nodes.music, fill: blue.lighten(78%)),
        node(t.nodes.genre, fill: blue.lighten(78%)),
        node(t.nodes.mood, fill: blue.lighten(78%)),
        node(t.nodes.energy, fill: blue.lighten(78%)),
        node(t.nodes.vector, fill: blue, ink: white),
      ),
    )
  })
  v(4mm)
  caption(t.g1_cap)
  v(8mm)

  // was: two charts
  grid(columns: (1fr, 1fr), column-gutter: 14mm,
    {
      // G2
      heading-box(t.g2_h)
      v(6mm)
      let scale = 92mm
      let bar(v, c) = block(width: 38mm, height: v * scale, fill: c, radius: (top: 3mm))
      block(width: 100%, height: 160mm, fill: white, radius: 8mm, inset: 12mm, {
        grid(columns: (1fr, 1fr), column-gutter: 10mm, align: bottom,
          ..for (key, a, b) in (("easy", 0.76, 0.91), ("hard", 0.69, 0.89)) {
            (stack(dir: ttb,
              grid(columns: (1fr, 1fr), column-gutter: 4mm, align: bottom + center,
                stack(dir: ttb, spacing: 3mm, text(size: 30pt, weight: "bold", [#calc.round(a * 100)%]), bar(a, blue.lighten(35%))),
                stack(dir: ttb, spacing: 3mm, text(size: 30pt, weight: "bold", [#calc.round(b * 100)%]), bar(b, blue)),
              ),
              v(4mm),
              grid(columns: (1fr, 1fr), column-gutter: 4mm, align: center,
                text(size: 26pt, t.g2_labels.top1), text(size: 26pt, t.g2_labels.top3)),
              v(5mm),
              align(center, text(size: 32pt, weight: "bold", t.g2_labels.at(key))),
            ),)
          },
        )
      })
      v(4mm)
      caption(t.g2_cap)
    },
    {
      // G3
      heading-box(t.g3_h)
      v(6mm)
      let rows = (("folk", 1.00, false), ("ring", 0.75, true), ("speechmusic", 0.64, true), ("foreign", 0.52, true),
        ("talk", 0.25, false), ("fx", 0.21, false), ("crowd", 0.09, false), ("applause", 0.07, false), ("nature", 0.03, false))
      let full = 100mm
      block(width: 100%, height: 160mm, fill: white, radius: 8mm, inset: 12mm, {
        grid(columns: (auto, 1fr), column-gutter: 6mm, row-gutter: 3mm, align: horizon + left,
          ..for (k, v, weak) in rows {
            (text(size: 26pt, t.g3_groups.at(k)),
             block(width: 100%, height: 12mm, {
               place(left + horizon, block(width: v * full, height: 9mm, fill: if weak { amber } else { blue }, radius: (right: 2mm)))
               place(left + horizon, dx: v * full + 3mm, text(size: 26pt, weight: "bold", fmt2(v)))
             }),)
          },
        )
      })
      v(4mm)
      caption(t.g3_cap)
    },
  )
  v(9mm)

  // und jetzt
  block(width: 100%, fill: navy, radius: 8mm, inset: 12mm, {
    grid(columns: (1fr, auto), column-gutter: 16mm, align: horizon,
      {
        text(size: 50pt, weight: "bold", fill: white, t.now_h)
        v(3mm)
        set text(size: body, fill: white)
        list(marker: text(fill: amber, [#sym.bullet]), t.now_result, t.now_limit, t.now_next)
      },
      grid(columns: 2, column-gutter: 10mm, align: center,
        ..for (file, label) in (("assets/qr_code.svg", t.qr_code), ("assets/qr_model.svg", t.qr_model)) {
          (stack(spacing: 4mm,
            block(fill: white, inset: 4mm, radius: 3mm, image(file, width: 38mm)),
            text(size: 28pt, weight: "bold", fill: white, label)),)
        },
      ),
    )
  })
  v(6mm)
  // sources
  text(size: 24pt, fill: mute)[Sources: Gong, Chung, Glass. AST: Audio Spectrogram Transformer. Interspeech 2021. \ Bogdanov et al. MTG-Jamendo dataset. 2019.]
})
