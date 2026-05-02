// profile/resume_templates/main.typ
// Renders data/jobs/<job_id>/resume.json into a PDF.
//
// Invoked as:
//   typst compile --input resume=<abs/path/to/resume.json> main.typ resume.pdf
//
// Pinned package: basic-resume v0.2.8
#import "@preview/basic-resume:0.2.8": *

// ---- Load data ---------------------------------------------------------
#let resume-path = sys.inputs.at("resume", default: "resume.json")
#let data = json(resume-path)

#let header = data.at("header", default: (:))
#let name = header.at("name", default: "")
#let email = header.at("email", default: "")
#let phone = header.at("phone", default: "")
#let links = header.at("links", default: ())

// Pull out github / linkedin / personal-site links so we can pass them to
// basic-resume in the spots it expects them.
#let find-link(label) = {
  let hit = ""
  for l in links {
    let lab = lower(l.at("label", default: ""))
    if hit == "" and lab == lower(label) {
      hit = l.at("url", default: "")
    }
  }
  hit
}

#let github-url = find-link("github")
#let linkedin-url = find-link("linkedin")
#let site-url = {
  let s = find-link("website")
  if s == "" { s = find-link("personal-site") }
  if s == "" { s = find-link("portfolio") }
  s
}

// ---- Page setup via #resume -------------------------------------------
#show: resume.with(
  author: name,
  email: email,
  phone: phone,
  github: github-url,
  linkedin: linkedin-url,
  personal-site: site-url,
  accent-color: "#000000",
  font: "New Computer Modern",
  paper: "us-letter",
)

// ---- Optional summary --------------------------------------------------
#let summary = data.at("summary", default: "")
#if summary != none and summary != "" [
  == Summary
  #summary
]

// ---- Skills ------------------------------------------------------------
#let skills = data.at("skills", default: (:))
#let lang = skills.at("languages", default: ())
#let frame = skills.at("frameworks", default: ())
#let infra = skills.at("infra", default: ())
#let other = skills.at("other", default: ())

#if (lang.len() + frame.len() + infra.len() + other.len()) > 0 [
  == Skills
  #if lang.len() > 0 [- *Languages:* #lang.join(", ")]
  #if frame.len() > 0 [- *Frameworks:* #frame.join(", ")]
  #if infra.len() > 0 [- *Infrastructure:* #infra.join(", ")]
  #if other.len() > 0 [- *Other:* #other.join(", ")]
]

// ---- Experience --------------------------------------------------------
#let experience = data.at("experience", default: ())
#if experience.len() > 0 [
  == Experience
  #for job in experience [
    #work(
      title: job.at("role", default: ""),
      location: job.at("location", default: ""),
      dates: job.at("start", default: "") + " -- " + job.at("end", default: ""),
      company: job.at("company", default: ""),
    )
    #for b in job.at("bullets", default: ()) [
      - #b
    ]
  ]
]

// ---- Projects ----------------------------------------------------------
#let projects = data.at("projects", default: ())
#if projects.len() > 0 [
  == Projects
  #for p in projects [
    #project(
      name: p.at("name", default: ""),
      role: (p.at("stack", default: ())).join(", "),
      dates: "",
      url: "",
    )
    #for b in p.at("bullets", default: ()) [
      - #b
    ]
    #if p.at("fake", default: false) == true [
      _[in progress]_
    ]
  ]
]

// ---- Education ---------------------------------------------------------
#let education = data.at("education", default: ())
#if education.len() > 0 [
  == Education
  #for e in education [
    #edu(
      institution: e.at("school", default: ""),
      location: "",
      dates: e.at("year", default: ""),
      degree: e.at("degree", default: ""),
    )
  ]
]
