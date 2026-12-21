# Symbolica state save/load through a plain File or GammaLoop PR #430's
# 256 KiB BufWriter/BufReader. The driver links Symbolica directly from the
# committed lock (no GammaLoop source input) and is built with GammaLoop's
# `release` profile by nix/symbolica-pr430-driver.nix.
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
  name = "symbolica-state-io";
  source = sourceRoot + "/suites/${name}";
  definition = builtins.fromJSON (builtins.readFile (source + "/suite.json"));
  shared = import ./symbolica-pr430-driver.nix { inherit pkgs craneLib sourceRoot; };
  profile = shared.profiles.release;
  driver = shared.drivers.release;
  binary = "${driver}/bin/symbolica-state-io";
  cases = [
    "symbols-5k.txt"
    "symbols-25k.txt"
  ];
in
mkBenchmark {
  inherit name;
  definition = definition // {
    tools = definition.tools // {
      driver = definition.tools.driver // {
        path = binary;
      };
    };
  };
  files = map (file: {
    source = source + "/cases/${file}";
    target = "cases/${file}";
  }) cases;
  assemble = ''
    # Argument rejection precedes every clock; a dependency dummy (which
    # accepts anything) must never become the benchmark executable.
    test "$(${binary} --version)" = ${lib.escapeShellArg definition.tools.driver.version}
    if ${binary} run no-such-variant "$out/cases/symbols-5k.txt" "$TMPDIR" >/dev/null 2>&1; then
      echo "symbolica-state-io driver accepted an unknown variant" >&2
      exit 1
    fi
  '';
  # Symbolica is a fixed dependency here, not the measured subject: the
  # benchmark measures GammaLoop PR #430's I/O strategy, which is a harness
  # variant. No source is mapped to the engine and no commit is invented.
  build = {
    inherit profile;
    adapter = {
      path = toString driver;
      derivation = builtins.unsafeDiscardStringContext driver.drvPath;
      cargo_lock_sha256 = shared.cargo_lock_sha256;
    };
  };
  comparisonContext = {
    benchmark_definition_sha256 = builtins.hashFile "sha256" (source + "/suite.json");
    inherit (shared) adapter_sources dependencies cargo_lock_sha256;
    ported_from = shared.ported_from // {
      commit = "143931b956043dd49ecad81275144be96e5039a2";
      files = [ "crates/gammaloop-api/src/state.rs" ];
    };
    io_buffer_bytes = 262144;
    inherit profile;
    cases_sha256 = lib.genAttrs cases (file: builtins.hashFile "sha256" (source + "/cases/${file}"));
    inherit (infrastructure)
      nixpkgs
      toolchain
      framework_sha256
      hyperfine
      ;
  };
}
