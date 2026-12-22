# GammaLoop UV power counting (`UltravioletGraph::compute_dod`) over frozen
# three-loop graph sets.
#
# The driver links GammaLoop's `crates/gammalooprs` from the dedicated flake
# input `gammaloop-uv`, so `--override-input gammaloop-uv` changes only the
# measured GammaLoop revision. The `gammaloop` input of the generation suites
# is not used here. Crates come only from the committed Cargo lock, and the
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
  name = "uv-power-counting";
  source = sourceRoot + "/suites/${name}";
  definition = builtins.fromJSON (builtins.readFile (source + "/suite.json"));
  driverRoot = source + "/driver";
  gammaloop = inputs.gammaloop-uv;
  lockPath = sourceRoot + "/nix/locks/${name}.lock";
  lockContents = builtins.readFile lockPath;
  manifest = builtins.replaceStrings [ "@GAMMALOOP_UV@" ] [ "${gammaloop}" ] (
    builtins.readFile (driverRoot + "/Cargo.toml")
  );
  binary = "uv-power-counting";
  # History and receipts need the full commit of the measured source. Local
  # `path:` trees carry no commit; override with `github:` or `git+file:`.
  revision =
    gammaloop.rev or (throw "gammaloop-uv must be a Git source with a full commit (use github:alphal00p/gammaloop/FULL_COMMIT or git+file:...?rev=FULL_COMMIT)");
  sources.gammaloop-uv = {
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
    # As GammaLoop's own workspace build (nix/rust-workspace.nix).
    nativeBuildInputs = [
      pkgs.pkg-config
      pkgs.gcc
      pkgs.gnum4
    ];
    buildInputs = [
      pkgs.openssl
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
    "rqft_ghG_3l.dot"
    "rqft_a_3l_no_ghost.dot"
    "scalar_3l_corpus.dot"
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
    # Argument rejection precedes GammaLoop initialisation and every clock; a
    # dependency dummy (which accepts anything) must never become the
    # benchmark executable. Require exit status 2 (CLI/fixture validation) so
    # an unrelated initialisation failure (status 1) cannot satisfy the check.
    expect_exit2() {
      local label="$1"
      shift
      set +e
      "$@" >/dev/null 2>&1
      local status=$?
      set -e
      if [ "$status" -ne 2 ]; then
        echo "UV power-counting driver check failed ($label): expected exit 2, got $status" >&2
        exit 1
      fi
    }
    expect_exit2 "invalid case" ${driver}/bin/${binary} __invalid_case__ "$out/fixtures/scalar_3l_corpus.dot"
    expect_exit2 "wrong fixture sha256" ${driver}/bin/${binary} rqft-ghg-3l-cycles "$out/fixtures/scalar_3l_corpus.dot"
    expect_exit2 "missing fixture argument" ${driver}/bin/${binary} scalar-3l-corpus-cycles
    test "$(${driver}/bin/${binary} --version)" = ${lib.escapeShellArg definition.tools.driver.version}
  '';
  inherit sources;
  subjects.gammalooprs = "gammaloop-uv";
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
