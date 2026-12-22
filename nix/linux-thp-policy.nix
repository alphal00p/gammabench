# Anonymous-arena churn under the kernel's THP policy versus GammaLoop PR #430's
# early `.init_array.00101` prctl(PR_SET_THP_DISABLE) constructor. One std-only
# source, two binaries: `--cfg thp_disable_ctor` links the constructor. On
# non-Linux systems the drivers only print their version and exit unsupported.
{
  pkgs,
  sourceRoot,
  toolchain,
  mkBenchmark,
  infrastructure,
  ...
}:
let
  inherit (pkgs) lib;
  name = "linux-thp-policy";
  source = sourceRoot + "/suites/${name}";
  definition = builtins.fromJSON (builtins.readFile (source + "/suite.json"));
  mainSource = source + "/driver/main.rs";
  profile = {
    opt_level = 3;
    edition = "2024";
    compiler = "rustc";
  };
  variants = {
    driver-thp-allowed = [ ];
    driver-thp-disabled = [
      "--cfg"
      "thp_disable_ctor"
    ];
  };
  driver =
    pkgs.runCommand "gammabench-linux-thp-policy"
      {
        nativeBuildInputs = [
          toolchain
          pkgs.stdenv.cc
        ];
      }
      ''
        mkdir -p "$out/bin"
        ${lib.concatStrings (
          lib.mapAttrsToList (tool: flags: ''
            rustc --edition=2024 -Copt-level=3 -Clinker=${pkgs.stdenv.cc}/bin/cc \
              --check-cfg 'cfg(thp_disable_ctor)' ${lib.escapeShellArgs flags} \
              ${mainSource} -o "$out/bin/${tool}"
          '') variants
        )}
      '';
  cases = [ "arena-churn-256m.txt" ];
in
mkBenchmark {
  inherit name;
  definition = definition // {
    tools = lib.mapAttrs (
      tool: value: value // { path = "${driver}/bin/${tool}"; }
    ) definition.tools;
  };
  files = map (file: {
    source = source + "/cases/${file}";
    target = "cases/${file}";
  }) cases;
  assemble = lib.concatStrings (
    lib.mapAttrsToList (tool: _: ''
      test "$(${driver}/bin/${tool} --version)" = ${lib.escapeShellArg definition.tools.${tool}.version}
    '') variants
  )
  + lib.optionalString pkgs.stdenv.hostPlatform.isLinux ''
    # The constructor must be linked into, and only into, the disabled binary.
    ${pkgs.binutils-unwrapped}/bin/objdump -t ${driver}/bin/driver-thp-disabled > disabled.symbols
    ${pkgs.binutils-unwrapped}/bin/objdump -t ${driver}/bin/driver-thp-allowed > allowed.symbols
    grep -q GAMMALOOP_CLI_DISABLE_THP disabled.symbols
    if grep -q GAMMALOOP_CLI_DISABLE_THP allowed.symbols; then
      echo "thp-allowed driver links the THP-disable constructor" >&2
      exit 1
    fi
  '';
  build = {
    inherit profile;
    adapter = {
      path = toString driver;
      derivation = builtins.unsafeDiscardStringContext driver.drvPath;
    };
  };
  comparisonContext = {
    benchmark_definition_sha256 = builtins.hashFile "sha256" (source + "/suite.json");
    adapter_sha256 = builtins.hashFile "sha256" mainSource;
    rustc_flags = variants;
    inherit profile;
    cases_sha256 = lib.genAttrs cases (file: builtins.hashFile "sha256" (source + "/cases/${file}"));
    ported_from = {
      repository = "https://github.com/alphal00p/gammaloop";
      pull_request = 430;
      head = "73fb474eea7a4b829935daaf84f837a3fb0cfbc6";
      base = "ec5210a53ada24297337aa0a6f8da92548bd321a";
      commit = "8f5226972f4b79399af8f0fd10ca16899d50c769";
      files = [ "crates/gammaloop-api/src/cli.rs" ];
    };
    inherit (infrastructure)
      nixpkgs
      toolchain
      framework_sha256
      hyperfine
      ;
  };
}
