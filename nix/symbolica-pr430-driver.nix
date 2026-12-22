# Shared by nix/symbolica-state-io.nix and nix/cargo-perf-profile.nix (not a
# registered recipe itself): builds the Symbolica driver crate in
# suites/symbolica-state-io/driver under one of GammaLoop's Cargo profiles.
#
# The crate's Cargo.toml copies GammaLoop's [profile.*] tables verbatim (PR #430
# head 73fb474eea), so `cargo --profile NAME` reproduces GammaLoop's settings.
# Crates come only from the committed Cargo.lock, a subset of GammaLoop's own
# lock (Symbolica `community` at ea07d9ab); every build runs --locked --offline.
{
  pkgs,
  craneLib,
  sourceRoot,
}:
let
  inherit (pkgs) lib;
  driverRoot = sourceRoot + "/suites/symbolica-state-io/driver";
  src = lib.fileset.toSource {
    root = driverRoot;
    fileset = lib.fileset.unions [
      (driverRoot + "/Cargo.toml")
      (driverRoot + "/Cargo.lock")
      (driverRoot + "/src")
    ];
  };
  cargoVendorDir = craneLib.vendorCargoDeps { inherit src; };
  # Effective settings of GammaLoop's profiles for the driver crate (it plays
  # the role of GammaLoop's own workspace crates). Cargo strips debug info by
  # default from profiles without it; crane disables incremental compilation, so
  # profiles without `codegen-units` get the non-incremental default of 16.
  profiles = {
    ci-optim = {
      name = "ci-optim";
      inherits = "dev-optim (inherits dev)";
      opt_level = 2;
      dependency_opt_level = 3;
      lto = false;
      codegen_units = 16;
      debug = false;
      strip = "debuginfo";
      debug_assertions = true;
      overflow_checks = true;
      incremental = false;
      edition = "2024";
    };
    perf = {
      name = "perf";
      inherits = "release";
      opt_level = 3;
      dependency_opt_level = 3;
      lto = "thin";
      codegen_units = 16;
      debug = false;
      strip = "symbols";
      debug_assertions = false;
      overflow_checks = false;
      incremental = false;
      edition = "2024";
    };
    release = {
      name = "release";
      inherits = null;
      opt_level = 3;
      dependency_opt_level = 3;
      lto = "fat";
      codegen_units = 16;
      debug = false;
      strip = "debuginfo";
      debug_assertions = false;
      overflow_checks = false;
      incremental = false;
      edition = "2024";
    };
  };
  build =
    profile:
    let
      args = {
        pname = "gammabench-symbolica-pr430-${profile}";
        version = "1.0.0";
        inherit src cargoVendorDir;
        strictDeps = true;
        CARGO_PROFILE = profile;
        cargoExtraArgs = "--locked --offline";
        # gmp-mpfr-sys builds GMP and MPFR from its bundled sources.
        nativeBuildInputs = [ pkgs.gnum4 ];
        # Licensing is supplied privately at runtime, never at build time.
        NO_SYMBOLICA_OEM_LICENSE = "1";
        # The profile workload reports the profile it was built with.
        GAMMABENCH_CARGO_PROFILE = profile;
        # Keep Cargo's own strip setting: binary_bytes is the profile's output.
        dontStrip = true;
        doCheck = false;
      };
    in
    craneLib.buildPackage (args // { cargoArtifacts = craneLib.buildDepsOnly args; });
  lockContents = builtins.readFile (driverRoot + "/Cargo.lock");
in
{
  inherit profiles;
  drivers = lib.mapAttrs (name: _: build name) profiles;
  cargo_lock_sha256 = builtins.hashString "sha256" lockContents;
  adapter_sources = {
    "Cargo.toml" = builtins.hashFile "sha256" (driverRoot + "/Cargo.toml");
    "src/common.rs" = builtins.hashFile "sha256" (driverRoot + "/src/common.rs");
    "src/state_io.rs" = builtins.hashFile "sha256" (driverRoot + "/src/state_io.rs");
    "src/profile_workload.rs" = builtins.hashFile "sha256" (driverRoot + "/src/profile_workload.rs");
  };
  dependencies.symbolica = {
    kind = "git";
    url = "https://github.com/symbolica-dev/symbolica.git";
    branch = "community";
    revision = "ea07d9ab5335af9112e8a4662b9f71554f051baa";
    features = [
      "integer-gmp"
      "float-mpfr"
    ];
  };
  ported_from = {
    repository = "https://github.com/alphal00p/gammaloop";
    pull_request = 430;
    head = "73fb474eea7a4b829935daaf84f837a3fb0cfbc6";
    base = "ec5210a53ada24297337aa0a6f8da92548bd321a";
  };
}
