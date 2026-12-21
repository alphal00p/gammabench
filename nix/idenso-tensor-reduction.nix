# Idenso tensor contraction and algebra reductions of frozen GammaLoop inputs.
#
# The driver links GammaLoop's `crates/idenso` from the dedicated flake input
# `gammaloop-idenso`, so `--override-input gammaloop-idenso` changes only the
# measured Idenso revision. The `gammaloop` input of the generation suites is
# not used here. Crates come only from the committed Cargo lock, and the
# compilation runs --locked --offline.
{
  pkgs,
  inputs,
  craneLib,
  sourceRoot,
  mkBenchmark,
  infrastructure,
  ...
}:
let
  inherit (pkgs) lib;
  name = "idenso-tensor-reduction";
  source = sourceRoot + "/suites/${name}";
  definition = builtins.fromJSON (builtins.readFile (source + "/suite.json"));
  driverRoot = source + "/driver";
  gammaloop = inputs.gammaloop-idenso;
  lockPath = sourceRoot + "/nix/locks/${name}.lock";
  lockContents = builtins.readFile lockPath;
  manifest = builtins.replaceStrings [ "@GAMMALOOP_IDENSO@" ] [ "${gammaloop}" ] (
    builtins.readFile (driverRoot + "/Cargo.toml")
  );
  binary = "idenso-tensor-reduction";
  # History and receipts need the full commit of the measured source. Local
  # `path:` trees carry no commit; override with `github:` or `git+file:`.
  revision =
    gammaloop.rev or (throw "gammaloop-idenso must be a Git source with a full commit (use github:alphal00p/gammaloop/FULL_COMMIT or git+file:...?rev=FULL_COMMIT)");
  sources.gammaloop-idenso = {
    kind = "git";
    url = "https://github.com/alphal00p/gammaloop.git";
    url_kind = "canonical-project";
    canonical_project_url = "https://github.com/alphal00p/gammaloop.git";
    inherit revision;
    nar_hash = gammaloop.narHash;
    store_path = "${gammaloop}";
  };
  # Mirrors GammaLoop's [profile.release] (driver/Cargo.toml).
  profile = {
    name = "release";
    opt_level = 3;
    lto = "fat";
    codegen_units = 16;
    debug = false;
    edition = "2024";
  };
  driverSource =
    dummy:
    pkgs.runCommand "${name}-driver-${if dummy then "dependencies" else "source"}" { } ''
      mkdir -p "$out/src"
      ${
        if dummy then
          ''echo 'fn main() {}' > "$out/src/main.rs"''
        else
          ''cp -R ${driverRoot + "/src"}/. "$out/src/"''
      }
      cp ${pkgs.writeText "${name}-Cargo.toml" manifest} "$out/Cargo.toml"
      cp ${lockPath} "$out/Cargo.lock"
    '';
  cargoVendorDir = craneLib.vendorCargoDeps { cargoLockContents = lockContents; };
  commonArgs = {
    pname = "gammabench-${name}";
    version = "1.0.0";
    inherit cargoVendorDir;
    strictDeps = true;
    cargoExtraArgs = "--locked --offline";
    nativeBuildInputs = [
      pkgs.pkg-config
      pkgs.gcc
      pkgs.gnum4
    ];
    buildInputs = [
      pkgs.gmp
      pkgs.mpfr
      pkgs.libmpc
    ];
    CC = "${pkgs.gcc}/bin/gcc";
    CXX = "${pkgs.gcc}/bin/g++";
    RUSTFLAGS = "-C linker=${pkgs.gcc}/bin/gcc";
    # Licensing is supplied privately at runtime, never at build time.
    NO_SYMBOLICA_OEM_LICENSE = "1";
    doCheck = false;
  };
  driver = craneLib.buildPackage (
    commonArgs
    // {
      src = driverSource false;
      # Generated trees share epoch mtimes with the dependency dummy.
      # Remove only its root artifact after inheritance; keep compiled deps.
      preBuild = "cargo clean --release --locked --offline -p gammabench-${name}";
      cargoArtifacts = craneLib.buildDepsOnly (commonArgs // { dummySrc = driverSource true; });
    }
  );
  fixtures = [
    "aa_aa_2l_gl16_integrated_uv_start_after_simplify_metrics.sym"
    "aa_aa_2l_gl16_odd_trace_term.sym"
    "d11_contracted_temporal_chain.sym"
    "fk0032-projected.expr"
    "massive-fermion-ladder.expr"
    "bmhv-separate-dirac-words.expr"
    "bmhv-settled-simplify.expr"
    "bmhv-settled-projection.expr"
  ];
in
mkBenchmark {
  inherit name;
  definition = definition // {
    tools = definition.tools // {
      driver = definition.tools.driver // {
        path = "${driver}/bin/${binary}";
      };
    };
  };
  files =
    map (file: {
      source = source + "/fixtures/${file}";
      target = "fixtures/${file}";
    }) fixtures
    ++ [
      {
        source = source + "/fixtures/ATTRIBUTION.md";
        target = "fixtures/ATTRIBUTION.md";
      }
    ];
  assemble = ''
    # Argument rejection precedes every clock; a dependency dummy (which
    # accepts anything) must never become the benchmark executable.
    if ${driver}/bin/${binary} __invalid_case__ /dev/null 1 >/dev/null 2>&1; then
      echo "Idenso driver accepted an invalid case (dependency dummy reused)" >&2
      exit 1
    fi
    if ${driver}/bin/${binary} gl16-contract "$out/fixtures/fk0032-projected.expr" 1 >/dev/null 2>&1; then
      echo "Idenso driver accepted a fixture with the wrong SHA-256" >&2
      exit 1
    fi
    zero_iter_status=0
    ${driver}/bin/${binary} gl16-contract "$out/fixtures/aa_aa_2l_gl16_integrated_uv_start_after_simplify_metrics.sym" 0 >/dev/null 2>&1 || zero_iter_status=$?
    if [ "$zero_iter_status" -ne 2 ]; then
      echo "Idenso driver must reject zero iterations with status 2 (got $zero_iter_status)" >&2
      exit 1
    fi
    test "$(${driver}/bin/${binary} --version)" = ${lib.escapeShellArg definition.tools.driver.version}
  '';
  inherit sources;
  subjects.idenso = "gammaloop-idenso";
  build = {
    inherit profile;
    adapter = {
      path = toString driver;
      derivation = builtins.unsafeDiscardStringContext driver.drvPath;
      cargo_lock_sha256 = builtins.hashString "sha256" lockContents;
    };
  };
  comparisonContext = {
    dependencies = lib.mapAttrs (_: value: builtins.removeAttrs value [ "store_path" ]) sources;
    inherit profile;
    inherit (infrastructure)
      toolchain
      nixpkgs
      hyperfine
      framework_sha256
      ;
    benchmark_definition_sha256 = builtins.hashFile "sha256" (source + "/suite.json");
    cargo_lock_sha256 = builtins.hashString "sha256" lockContents;
    adapter_sources = {
      "main.rs" = builtins.hashFile "sha256" (driverRoot + "/src/main.rs");
      "Cargo.toml" = builtins.hashFile "sha256" (driverRoot + "/Cargo.toml");
    };
    fixtures_sha256 = lib.genAttrs fixtures (file: builtins.hashFile "sha256" (source + "/fixtures/${file}"));
  };
}
