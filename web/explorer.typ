#import "/src/gammabench/assets/components.typ": el
#import "/src/gammabench/assets/matrix.typ": matrix-select

// Metadata is for discovery; linked reports retain the measurement boundaries.
#let explorer-scopes = (
  ("", "All"),
  ("gammaloop-ci", "GammaLoop CI"),
  ("graphs-diagrams", "Graphs & diagrams"),
  ("framework-examples", "Examples"),
)

#let explorer(catalog, root: "", model: none, main-root: none, local-prefixes: none, defaults: none) = {
  assert(catalog.schema_version == 1, message: "Unsupported explorer catalog")
  let attrs = (
    id: "benchmark-explorer", "aria-label": "Benchmark explorer",
    "data-catalog": json.encode(catalog, pretty: false), "data-root": root,
  )
  if model != none { attrs.insert("data-list-model", json.encode(model, pretty: false)) }
  if main-root != none { attrs.insert("data-main-root", main-root) }
  if local-prefixes != none { attrs.insert("data-local-prefixes", json.encode(local-prefixes, pretty: false)) }
  if defaults != none { attrs.insert("data-defaults", json.encode(defaults, pretty: false)) }
  el("section", class: "benchmark-explorer", attrs: attrs)[
    #el("header", class: "explorer-heading")[
      #el("div", class: "explorer-title")[
        #el("h1")[Benchmarks]
        #el("p", class: "explorer-count", attrs: (id: "explorer-count", "aria-live": "polite"))[Registered benchmark cases]
      ]
      #if model != none {
        el("div", class: "explorer-heading-actions")[
          #el("a", class: "list-pin-jump", attrs: (href: "#list-pins", id: "list-pin-jump", hidden: ""), [Pinned ↑])
          #el("div", class: "list-views", attrs: (role: "group", "aria-label": "Inline list view"))[
            #for view in ("history", "compare") {
              el("button", class: "list-view-button", attrs: (type: "button", "data-list-view": view,
                "aria-pressed": if view == "history" { "true" } else { "false" }),
                if view == "history" { "History" } else { "Compare" })
            }
          ]
        ]
      }
    ]
    #if model != none {
      el("section", class: "list-pinboard", attrs: (id: "list-pins", "aria-label": "Pinned measurements", hidden: ""))[]
    }
    #el("div", class: "explorer-controls", attrs: (id: "explorer-controls", hidden: ""))[
      #el("nav", class: "explorer-scopes", attrs: (id: "explorer-scopes", "aria-label": "Benchmark suites"))[
        #for (tag, label) in explorer-scopes {
          el("button", class: "explorer-scope", attrs: (type: "button", "data-scope-tag": tag, "aria-pressed": "false"), (
            el("span", class: "explorer-scope-label", label),
            el("span", class: "explorer-scope-count", attrs: ("data-scope-count": tag))[],
          ).join())
        }
      ]
      #el("div", class: "explorer-toolbar")[
        #el("div", class: "explorer-search-area")[
          #el("label", class: "explorer-search-label explorer-visually-hidden", attrs: ("for": "explorer-keywords"))[Keywords]
          #el("input", class: "explorer-search", attrs: (
            id: "explorer-keywords", type: "search", autocomplete: "off", maxlength: "500",
            role: "combobox", "aria-autocomplete": "list", "aria-haspopup": "listbox",
            "aria-controls": "explorer-suggestions", "aria-expanded": "false",
            "aria-describedby": "explorer-suggestion-help",
            placeholder: "Search workloads, benchmarks, metadata…",
          ))[]
          #el("ul", class: "explorer-suggestions", attrs: (
            id: "explorer-suggestions", role: "listbox", "aria-label": "Tags, values and fields", hidden: "",
          ))[]
        ]
        #el("button", class: "explorer-button explorer-filter-toggle", attrs: (
          id: "explorer-add", type: "button", "aria-expanded": "false", "aria-controls": "explorer-builder",
        ), "Filters")
        #el("div", class: "explorer-group-control", attrs: (id: "explorer-group-label", hidden: ""), matrix-select("explorer-group", "Group by", []))
        #el("button", class: "explorer-quiet explorer-clear", attrs: (id: "explorer-clear", type: "button"))[Clear filters]
      ]
      #el("span", class: "explorer-visually-hidden", attrs: (id: "explorer-suggestion-help"))[
        Type to suggest declared tags, values and fields. Use arrow keys to select, Enter to choose, and Escape to dismiss. Keywords can also remain plain text.
      ]
      #el("p", class: "explorer-suggestion-feedback", attrs: (id: "explorer-suggestion-feedback", role: "status", hidden: ""))[]
      #el("div", class: "explorer-query-row")[
        #el("div", class: "explorer-chips", attrs: (id: "explorer-chips", "aria-label": "Active filters"))[]
        #if model != none { el("div", class: "list-scope", attrs: (id: "list-scope"))[] }
      ]
      #el("form", class: "explorer-builder", attrs: (id: "explorer-builder", "aria-label": "Field filter editor", hidden: ""))[
        #el("div", class: "explorer-builder-grid")[
          #matrix-select("explorer-field", "Field", [])
          #matrix-select("explorer-operator", "Condition", [])
          #el("label", attrs: (id: "explorer-value-label"), (el("span", "Value"), el("span", attrs: (id: "explorer-value-slot"), [])).join())
          #el("div", class: "explorer-editor-actions")[
            #el("button", class: "explorer-button explorer-primary", attrs: (id: "explorer-apply", type: "submit"))[Add]
            #el("button", class: "explorer-quiet", attrs: (id: "explorer-cancel", type: "button"))[Cancel]
          ]
        ]
        #el("div", class: "explorer-editor-meta", el("span", attrs: (id: "explorer-field-help"))[])
        #el("p", attrs: (id: "explorer-error", role: "alert", hidden: ""))[]
      ]
    ]
    #el("p", class: "explorer-notice", attrs: (id: "explorer-notice", role: "status", hidden: ""))[]
    #if model != none {
      el("section", class: "list-overview", attrs: (id: "list-overview", "aria-label": "CI Trends", hidden: ""))[]
      el("section", class: "tool-comparisons", attrs: (id: "list-comparisons", "aria-label": "Tool Comparisons", hidden: ""))[]
      el("details", class: "list-options list-help", attrs: (id: "list-help", hidden: ""))[
        #el("summary")[How to read]
        #el("div", attrs: (id: "list-help-content"))[]
      ]
    }
    #el("div", attrs: (id: "explorer-results"))[
      #if catalog.cases.len() == 0 { el("p", class: "explorer-empty")[No benchmark cases are registered yet.] }
      #if catalog.cases.len() > 0 {
        el("div", class: "explorer-table-wrap")[
          #el("table", class: "explorer-table")[
            #el("thead")[#el("tr")[
              #for title in ("Benchmark case", "Benchmark", "Captures") { el("th", attrs: (scope: "col"), title) }
            ]]
            #el("tbody")[
              #for item in catalog.cases {
                el("tr")[
                  #el("td")[#el("a", attrs: (href: root + item.href), item.title) #el("span", class: "explorer-description", item.description)]
                  #el("td", item.benchmark_title)
                  #el("td")[
                    #if item.captures.len() > 0 {
                      let capture-href = item.captures.first().at("href", default: item.href)
                      let capture-base = if main-root == none or local-prefixes == none or not (capture-href.starts-with("docs/results/") or capture-href.starts-with("snapshots/")) {
                        root
                      } else if local-prefixes.any(prefix => capture-href.starts-with(prefix)) {
                        root
                      } else {
                        main-root
                      }
                      link(capture-base + capture-href, "Retained report and evidence")
                    } else { [No captures] }
                  ]
                ]
              }
            ]
          ]
        ]
      }
    ]
    #el("section", attrs: (id: "explorer-inspector", "aria-label": "Selected case metadata", hidden: ""))[]
    #el("noscript")[Search and filters need JavaScript. The registered cases and their evidence links remain available above.]
  ]
}
