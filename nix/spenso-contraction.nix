# Spenso ParamTensor contraction of large deterministic symbolic tensors.
#
# The driver links GammaLoop's `crates/spenso` from the dedicated flake input
# `gammaloop-spenso`, so `--override-input gammaloop-spenso` changes only the
# measured Spenso revision. The other GammaLoop inputs are not used here.
# Crates come only from the committed Cargo lock, and the compilation runs
# --locked --offline.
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
  name = "spenso-contraction";
  source = sourceRoot + "/suites/${name}";
  definition = builtins.fromJSON (builtins.readFile (source + "/suite.json"));
  driverRoot = source + "/driver";
  gammaloop = inputs.gammaloop-spenso;
  lockPath = sourceRoot + "/nix/locks/${name}.lock";
  lockContents = builtins.readFile lockPath;
  manifest = builtins.replaceStrings [ "@GAMMALOOP_SPENSO@" ] [ "${gammaloop}" ] (
    builtins.readFile (driverRoot + "/Cargo.toml")
  );
  binary = "spenso-contraction";
  # History and receipts need the full commit of the measured source. Local
  # `path:` trees carry no commit; override with `github:` or `git+file:`.
  revision =
    gammaloop.rev or (throw "gammaloop-spenso must be a Git source with a full commit (use github:alphal00p/gammaloop/FULL_COMMIT or git+file:...?rev=FULL_COMMIT)");
  sources.gammaloop-spenso = {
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
  assemble = ''
    # Argument rejection precedes every clock; a dependency dummy (which
    # accepts anything) must never become the benchmark executable.
    invalid_case_status=0
    ${driver}/bin/${binary} __invalid_case__ 1 >/dev/null 2>&1 || invalid_case_status=$?
    if [ "$invalid_case_status" -ne 2 ]; then
      echo "Spenso driver must reject an unknown case with status 2 (got $invalid_case_status; dependency dummy reused?)" >&2
      exit 1
    fi
    zero_iter_status=0
    ${driver}/bin/${binary} grouped-single-dense 0 >/dev/null 2>&1 || zero_iter_status=$?
    if [ "$zero_iter_status" -ne 2 ]; then
      echo "Spenso driver must reject zero iterations with status 2 (got $zero_iter_status)" >&2
      exit 1
    fi
    test "$(${driver}/bin/${binary} --version)" = ${lib.escapeShellArg definition.tools.driver.version}
  '';
  inherit sources;
  subjects.spenso = "gammaloop-spenso";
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
  };
}
