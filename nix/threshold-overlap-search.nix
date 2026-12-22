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
  source = sourceRoot + "/suites/threshold-overlap-search";
  definition = builtins.fromJSON (builtins.readFile (source + "/suite.json"));
  driverRoot = source + "/driver";
  driverSource = lib.fileset.toSource {
    root = driverRoot;
    fileset = lib.fileset.unions [
      (driverRoot + "/Cargo.toml")
      (driverRoot + "/Cargo.lock")
      (driverRoot + "/src")
    ];
  };
  # Crates come only from the committed Cargo.lock: each is a checksum-pinned
  # fixed-output fetch, and the compilation itself runs --locked --offline.
  commonArgs = {
    pname = "gammabench-threshold-overlap-search";
    version = "1.0.0";
    src = driverSource;
    strictDeps = true;
    cargoExtraArgs = "--locked --offline";
    doCheck = false;
  };
  driver = craneLib.buildPackage (
    commonArgs
    // {
      cargoArtifacts = craneLib.buildDepsOnly commonArgs;
    }
  );
  cases = [
    "interleaved-clusters-12.json"
    "interleaved-clusters-24.json"
  ];
in
mkBenchmark {
  name = "threshold-overlap-search";
  definition = definition // {
    tools = definition.tools // {
      driver = definition.tools.driver // {
        path = "${driver}/bin/threshold-overlap-search";
      };
    };
  };
  files = map (name: {
    source = source + "/cases/${name}";
    target = "cases/${name}";
  }) cases;
  # The kernel is a self-contained port, not a build of an upstream GammaLoop
  # revision, so no source is mapped to the engine and no commit is invented.
  build.adapter = {
    path = toString driver;
    derivation = builtins.unsafeDiscardStringContext driver.drvPath;
  };
  comparisonContext = {
    benchmark_definition_sha256 = builtins.hashFile "sha256" (source + "/suite.json");
    adapter_sha256 = {
      main = builtins.hashFile "sha256" (driverRoot + "/src/main.rs");
      certificate = builtins.hashFile "sha256" (driverRoot + "/src/certificate.rs");
      manifest = builtins.hashFile "sha256" (driverRoot + "/Cargo.toml");
      lock = builtins.hashFile "sha256" (driverRoot + "/Cargo.lock");
    };
    ported_from = {
      repository = "https://github.com/alphal00p/gammaloop";
      pull_request = 439;
      head = "178448b2565585791e4f72f6e1f2a9e2b871b748";
      base = "ec5210a53ada24297337aa0a6f8da92548bd321a";
      files = [
        "crates/gammalooprs/src/subtraction/overlap_subspace.rs"
        "crates/gammalooprs/src/subtraction/overlap_subspace_certificate.rs"
      ];
    };
    solver = {
      name = "clarabel";
      version = "0.11.1";
      checksum = "d950c870fad4feed732bc3f7da489d223ba3911eac0522e6512eed7e659cfafe";
    };
    profile = {
      name = "release";
      opt_level = 3;
      codegen_units = 1;
      debug = false;
      edition = "2024";
    };
    inherit (infrastructure)
      nixpkgs
      toolchain
      framework_sha256
      hyperfine
      ;
  };
}
