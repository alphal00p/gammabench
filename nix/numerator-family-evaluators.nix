# GammaLoop numerator-family preparation and evaluator construction, measured
# as complete `gammaloop` generation CLI processes over frozen run cards.
#
# The CLI is GammaLoop's own `gammaloop-api` binary, built from the dedicated
# flake input `gammaloop-evaluators` with that revision's own Cargo.lock, so
# `--override-input gammaloop-evaluators` changes only the measured GammaLoop
# revision (sources and, if it changed them, its locked dependencies). The
# `gammaloop` input of the generation suites is not used here. Compilation runs
# --locked --offline from the vendored lock.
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
  name = "numerator-family-evaluators";
  source = sourceRoot + "/suites/${name}";
  definition = builtins.fromJSON (builtins.readFile (source + "/suite.json"));
  gammaloop = inputs.gammaloop-evaluators;
  lockPath = gammaloop + "/Cargo.lock";
  lockContents = builtins.readFile lockPath;
  # History and receipts need the full commit of the measured source. Local
  # `path:` trees carry no commit; override with `github:` or `git+file:`.
  revision =
    gammaloop.rev or (throw "gammaloop-evaluators must be a Git source with a full commit (use github:alphal00p/gammaloop/FULL_COMMIT or git+file:...?rev=FULL_COMMIT)");
  sources.gammaloop-evaluators = {
    kind = "git";
    url = "https://github.com/alphal00p/gammaloop.git";
    url_kind = "canonical-project";
    canonical_project_url = "https://github.com/alphal00p/gammaloop.git";
    inherit revision;
    nar_hash = gammaloop.narHash;
    store_path = "${gammaloop}";
  };
  # The measured binary crate's own edition (gammaloop-api declares 2021,
  # unlike the workspace default), or the workspace's when it inherits it.
  apiPackage = (builtins.fromTOML (builtins.readFile (gammaloop + "/crates/gammaloop-api/Cargo.toml"))).package;
  edition =
    if builtins.isAttrs apiPackage.edition then
      (builtins.fromTOML (builtins.readFile (gammaloop + "/Cargo.toml"))).workspace.package.edition
    else
      apiPackage.edition;
  # The measured revision's own [profile.release], read from its Cargo.toml
  # and merged under its `.cargo/config.toml` (which Cargo lets override the
  # manifest), so the receipt records the settings that revision was built
  # with. Omitted keys take Cargo's documented release defaults: opt-level 3,
  # lto false, 16 codegen units, no debug info, unwinding panics and no debug
  # assertions or overflow checks. Incremental compilation is not recorded:
  # crane exports CARGO_BUILD_INCREMENTAL=false, overriding the profile.
  releaseProfile =
    path:
    if builtins.pathExists path then
      ((builtins.fromTOML (builtins.readFile path)).profile or { }).release or { }
    else
      { };
  release = lib.recursiveUpdate (releaseProfile (gammaloop + "/Cargo.toml")) (
    releaseProfile (gammaloop + "/.cargo/config.toml")
  );
  # Cargo's equivalent spellings: `lto = true` is fat LTO; `debug` accepts
  # booleans, levels and names.
  ltoMode = value: if value == true then "fat" else value;
  debugLevel =
    value:
    if value == false || value == 0 || value == "none" then
      false
    else if value == true || value == 2 then
      "full"
    else if value == 1 then
      "limited"
    else
      value;
  profile = {
    name = "release";
    opt_level = release.opt-level or 3;
    lto = ltoMode (release.lto or false);
    codegen_units = release.codegen-units or 16;
    debug = debugLevel (release.debug or false);
    panic = release.panic or "unwind";
    debug_assertions = release.debug-assertions or false;
    overflow_checks = release.overflow-checks or false;
    # Every key the revision declares, including any not normalized above.
    declared = release;
    inherit edition;
  };
  cargoVendorDir = craneLib.vendorCargoDeps { cargoLockContents = lockContents; };
  commonArgs = {
    pname = "gammabench-gammaloop-cli";
    version = "0.1.0";
    src = gammaloop;
    inherit cargoVendorDir;
    strictDeps = true;
    # The default `cli` feature only: no Python, UFO import or stub generation.
    cargoExtraArgs = "--locked --offline -p gammaloop-api --bin gammaloop";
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
    # Licensing is supplied privately at runtime, never at build time: do not
    # embed GammaLoop's Symbolica application key in the measured CLI.
    NO_SYMBOLICA_OEM_LICENSE = "1";
    doCheck = false;
  };
  cli = craneLib.buildPackage (
    commonArgs
    // {
      # The dependency build only needs compiled artifacts, not a check pass.
      cargoArtifacts = craneLib.buildDepsOnly (commonArgs // { cargoCheckCommand = "true"; });
    }
  );
  binary = "${cli}/bin/gammaloop";
  python = pkgs.python313;
  fixtures = [
    "ATTRIBUTION.md"
    "epem-tth-gl297.dot"
    "gluon-self-energy-gl1.dot"
  ];
  cards = [
    "gl297-nnlo-thresholds.toml"
    "gl1-thermal-tensors.toml"
  ];
in
mkBenchmark {
  inherit name;
  definition = definition // {
    tools = definition.tools // {
      gammaloop = definition.tools.gammaloop // {
        path = binary;
        version = revision;
      };
      python = definition.tools.python // {
        path = "${python}/bin/python3";
        version = "Python ${python.version}";
      };
    };
  };
  files =
    map (file: {
      source = source + "/fixtures/${file}";
      target = "fixtures/${file}";
    }) fixtures
    ++ map (file: {
      source = source + "/cards/${file}";
      target = "cards/${file}";
    }) cards
    ++ [
      {
        source = source + "/reference.json";
        target = "reference.json";
      }
      {
        source = source + "/validate.py";
        target = "validate.py";
      }
    ];
  assemble = ''
    # The measured executable must be the real CLI, not a dependency dummy.
    case "$(${binary} --version)" in
      "gammaLoop "*) ;;
      *)
        echo "gammaloop --version did not identify the GammaLoop CLI" >&2
        exit 1
        ;;
    esac
    ${python}/bin/python3 -I "$out/validate.py" --self-check "$out/reference.json"
  '';
  inherit sources;
  subjects.gammaloop = "gammaloop-evaluators";
  build = {
    inherit profile;
    # The measured revision's own Cargo.lock is part of its source tree and
    # NAR hash, which move with the subject; it is not a fixed build setting.
    adapter = {
      path = toString cli;
      derivation = builtins.unsafeDiscardStringContext cli.drvPath;
    };
  };
  comparisonContext = {
    # The measured revision's own sources and Cargo.lock move with the subject;
    # the harness, definition, cards, fixtures, reference and build settings must match.
    inherit profile;
    inherit (infrastructure)
      toolchain
      nixpkgs
      hyperfine
      framework_sha256
      ;
    benchmark_definition_sha256 = builtins.hashFile "sha256" (source + "/suite.json");
    python = toString python;
    # The timed process is GammaLoop's own CLI; the validator is this suite's
    # only harness code. Revision pairs and history lines require it unchanged.
    harness_sha256 = builtins.hashFile "sha256" (source + "/validate.py");
    reference_sha256 = builtins.hashFile "sha256" (source + "/reference.json");
    cards_sha256 = lib.genAttrs cards (file: builtins.hashFile "sha256" (source + "/cards/${file}"));
    fixtures_sha256 = lib.genAttrs fixtures (file: builtins.hashFile "sha256" (source + "/fixtures/${file}"));
  };
}
