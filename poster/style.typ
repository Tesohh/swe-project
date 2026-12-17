// shared colors and helpers
#let purple = rgb("#B02EF0")
#let purple-soft = rgb("#E9C6FB")
#let purple-mid = rgb("#C98BF3")
#let purple-dark = rgb("#5B1A9E")
#let pink = rgb("#E8336D")
#let blue = rgb("#0080E6")
#let navy = rgb("#10203A")
#let paper = rgb("#F7F5FB")
#let amber = rgb("#F5A524")
#let mute = rgb("#5B6779")
#let body = 30pt

#let heading-box(msg) = text(size: 36pt, weight: "bold", fill: navy, msg)
#let caption(msg) = text(size: 26pt, fill: mute, msg)

#let fmt2(x) = {
  let c = int(calc.round(x * 100))
  if c >= 100 { "1.00" } else if c < 10 { "0.0" + str(c) } else { "0." + str(c) }
}
