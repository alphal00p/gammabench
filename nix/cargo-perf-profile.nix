# One Symbolica workload built under GammaLoop's ci-optim, perf (thin LTO, PR
# #430) and release (fat LTO) Cargo profiles from the same source and lock by
# nix/symbolica-pr430-driver.nix. Each profile's executable is a task variant.
{
  pkgs,
  craneLib,
  sourceRoot,
  mkBenchmark,
  infrastructure,
  ...
}:
let
  inherit (pkgs) lib;
  name = "cargo-perf-profile";
  source = sourceRoot + "/suites/${name}";
  definition = builtins.fromJSON (builtins.readFile (source + "/suite.json"));
  shared = import ./symbolica-pr430-driver.nix { inherit pkgs craneLib sourceRoot; };
  # Suite tool ID -> GammaLoop Cargo profile.
  tools = {
    driver-ci-optim = "ci-optim";
    driver-perf = "perf";
    driver-release = "release";
  };
  binary = tool: "${shared.drivers.${tools.${tool}}}/bin/symbolica-profile-workload";
  cases = [
    "expand-heavy.txt"
    "rational-heavy.txt"
  ];
in
mkBenchmark {
  inherit name;
  definition = definition // {
    tools = lib.mapAttrs (tool: value: value // { path = binary tool; }) definition.tools;
  };
  files = map (file: {
    source = source + "/cases/${file}";
    target = "cases/${file}";
  }) cases;
  assemble = ''
    ${lib.concatStrings (
      lib.mapAttrsToList (tool: _: ''
        test "$(${binary tool} --version)" = ${lib.escapeShellArg definition.tools.${tool}.version}
        if ${binary tool} "$out/cases/no-such-case.txt" >/dev/null 2>&1; then
          echo "${tool} accepted a missing workload (dependency dummy reused)" >&2
          exit 1
        fi
      '') tools
    )}
    # Record each profile's executable size next to its profile settings.
    python - <<'PY'
    import json, os
    path = os.path.join(os.environ["out"], "nix-build-receipt.json")
    receipt = json.load(open(path))
    sizes = ${builtins.toJSON (lib.mapAttrs (tool: _: binary tool) tools)}
    receipt["comparison_context"]["binary_bytes"] = {
        tool: os.path.getsize(executable) for tool, executable in sorted(sizes.items())
    }
    with open(path, "w") as stream:
        json.dump(receipt, stream)
    PY
  '';
  build = {
    adapters = lib.mapAttrs (
      tool: profile:
      let
        driver = shared.drivers.${profile};
      in
      {
        path = toString driver;
        derivation = builtins.unsafeDiscardStringContext driver.drvPath;
        cargo_profile = profile;
      }
    ) tools;
    cargo_lock_sha256 = shared.cargo_lock_sha256;
  };
  comparisonContext = {
    benchmark_definition_sha256 = builtins.hashFile "sha256" (source + "/suite.json");
    inherit (shared) adapter_sources dependencies cargo_lock_sha256;
    ported_from = shared.ported_from // {
      commit = "fa5043fa32cbbbcb0472369933a72e07734ccce4";
      files = [ "Cargo.toml" ];
    };
    profiles = lib.mapAttrs (_: profile: shared.profiles.${profile}) tools;
    cases_sha256 = lib.genAttrs cases (file: builtins.hashFile "sha256" (source + "/cases/${file}"));
    inherit (infrastructure)
      nixpkgs
      toolchain
      framework_sha256
      hyperfine
      ;
  };
}
