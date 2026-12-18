#import "/src/gammabench/assets/components.typ": *
#import "explorer.typ": explorer
#import "list.typ": list-model

#let projected = json(sys.inputs.at("catalog-path"))
#let registry = json("benchmarks.json")
#let source-links = json("source-links.json").repositories
#let preview-path = sys.inputs.at("preview-context", default: "")
#let preview = if preview-path == "" { none } else { json(preview-path) }
#let preview-assets = if preview == none { "assets/" } else { preview.at("assets", default: "assets/") }
#let preview-main-root = if preview == none { none } else { preview.at("main_root", default: none) }
#let preview-local-prefixes = if preview == none { none } else { preview.at("local_prefixes", default: none) }
#let proposals = if preview == none { (:) } else {
  let values = (:)
  for id in preview.snapshots { values.insert(id, preview.ci) }
  values
}
#let model = list-model(projected, registry, proposals: proposals, source-links: source-links)
#let catalog = (schema_version: projected.schema_version, fields: projected.fields,
  cases: projected.cases.map(item => if preview == none { item } else { item + (href: item.href.replace("index.html?", "explore.html?")) }))
#let home = if preview == none { "index.html" } else { "explore.html" }
// Registry defaults the list uses to choose a first chart; measurements stay in the model.
#let explorer-defaults = (
  isPreview: preview != none,
  families: registry.benchmarks.map(item => item.family).dedup(),
  defaultCases: registry.benchmarks.fold((:), (values, item) => {
    if item.at("default_case", default: none) != none { values.insert(item.id, item.default_case) }
    values
  }),
  defaultMetrics: registry.benchmarks.fold((:), (values, item) => {
    if item.at("default_metric", default: none) != none { values.insert(item.id, item.default_metric) }
    values
  }),
  benchmarks: registry.benchmarks.fold((:), (values, item) => {
    values.insert(item.id, (
      family: item.family,
      title: item.at("title", default: item.id),
      default_case: item.at("default_case", default: none),
      default_metric: item.at("default_metric", default: none),
    ))
    values
  }),
)
#let ui-version = "?ui=redesign-v9"

#let preview-notice(root) = if preview != none {
  el("aside", class: "preview-notice", attrs: ("aria-label": "Proposed PR measurement",
    "data-proposed-candidate": preview.ci.candidate, "data-proposed-repository": preview.ci.repository_url,
    "data-captured-at": preview.at("captured_at", default: "")))[
    #el("div", class: "preview-heading")[
      #el("strong")[#link(preview.ci.repository_url + "/pull/" + str(preview.ci.pr), "Proposed PR #" + str(preview.ci.pr))]
      #link(preview.ci.repository_url + "/commit/" + preview.ci.candidate, preview.ci.candidate.slice(0, 12))
      #el("span", "Gate: " + ("Passed", "Regression or correctness failure", "Inconclusive").at(preview.status))
      #if preview.at("captured_at", default: "") != "" {
        el("span", "Captured " + preview.captured_at.split("T").first() + " UTC")
      }
    ]
    #if preview.snapshots.len() == 0 { el("p")[No candidate measurements are available for this run.] }
    #if preview.at("missing_cases", default: ()).len() > 0 {
      el("p", "PR measurements unavailable for: " + preview.missing_cases.join(", ") + ".")
    }
    #el("p")[
      #link(root + "summary.html")[Run summary] ·
      #link(root + "../../runs.html")[All runs for this PR] ·
      #link("https://alphal00p.github.io/gammabench/ci-history/")[Main history]
    ]
  ]
}

#let list-page(
  root: "",
  assets: preview-assets,
  main-root: preview-main-root,
  local-prefixes: preview-local-prefixes,
) = bench-document(
  "Benchmarks", "Independent tool histories, recorded comparisons and exact measurement pins.",
  assets: assets, home: root + home, current: "benchmarks",
  scripts: ("list.js" + ui-version, "explorer.js" + ui-version),
  styles: ("explorer.css" + ui-version, "list.css" + ui-version),
)[
  #preview-notice(root)
  #explorer(catalog, root: root, model: model, main-root: main-root, local-prefixes: local-prefixes,
    defaults: explorer-defaults)
]

// Former browsing URLs preserve their query and fragment in the list. Complete
// immutable reports under docs/results/CAPTURE remain separate evidence URLs.
#let redirect-page(target, defaults, title, assets) = bench-document(
  title, "Open this selection in the benchmark list.", assets: assets, home: target,
  scripts: ("list-redirect.js",),
)[
  #hero(compact: true)[
    = #title
    #el("p", attrs: (id: "list-redirect", "data-target": target, "data-defaults": json.encode(defaults, pretty: false)))[
      #link(target + "?" + defaults.pairs().map(((key, value)) => key + "=" + value).join("&"))[Open in the benchmark list →]
    ]
  ]
]

#document("index.html")[#list-page()]
#document("docs/results/index.html")[#list-page(
  root: "../../",
  assets: "../../" + preview-assets,
  main-root: if preview-main-root == none { none } else { "../../" + preview-main-root },
)]
#document("ci-history/index.html")[
  #redirect-page("../" + home, (tag: "gammaloop-ci", tab: "history"), "GammaLoop CI history", "../" + preview-assets)
]
#for benchmark in registry.benchmarks {
  assert(benchmark.id.match(regex("^[a-z0-9][a-z0-9-]*$")) != none, message: "Unsafe benchmark URL")
  document("benchmarks/" + benchmark.id + "/index.html")[
    #redirect-page("../../" + home, (benchmark: benchmark.id), benchmark.title, "../../" + preview-assets)
  ]
}
#document("404.html")[
  #bench-document("Page not found", "Return to the benchmark list.", assets: "/gammabench/assets/", home: "/gammabench/")[
    #hero(compact: true)[
      = Page not found
      Return to #link("/gammabench/")[the benchmark list].
    ]
  ]
]
