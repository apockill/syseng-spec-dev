{
  description = "The systems-engineering spec toolkit: the `spec` command, and a development environment";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-26.05";
  };

  outputs =
    { self, nixpkgs }:
    let
      supportedSystems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = f: nixpkgs.lib.genAttrs supportedSystems (system: f system);
      pythonFor = pkgs: pkgs.python3.withPackages (ps: [ ps.pyyaml ps.pydantic ps.pytest ]);
      linters = pkgs: [ pkgs.ruff pkgs.pyrefly pkgs.markdownlint-cli2 pkgs.prettier ];
    in
    {
      # `nix profile install <this repo>` puts `spec` on the PATH; `nix run <this repo> -- check` runs it once.
      packages = forAllSystems (
        system:
        let
          pkgs = import nixpkgs { inherit system; };
          ps = pkgs.python3Packages;
        in
        rec {
          syseng = ps.buildPythonApplication {
            pname = "syseng";
            version = builtins.head (builtins.match ".*\nVERSION = ([0-9]+)\n.*" (builtins.readFile ./src/syseng/version.py));
            pyproject = true;
            src = ./.;
            build-system = [ ps.hatchling ];
            dependencies = [ ps.pyyaml ps.pydantic ];
            pythonImportsCheck = [ "syseng" ];
            meta = {
              description = "Systems-engineering spec toolkit";
              mainProgram = "spec";
            };
          };
          default = syseng;
        }
      );

      # The linters, run by `nix flake check` over the files git tracks, which is all that `self` holds.
      checks = forAllSystems (
        system:
        let
          pkgs = import nixpkgs { inherit system; };
          lint = name: command: pkgs.runCommand name { nativeBuildInputs = [ (pythonFor pkgs) ] ++ linters pkgs; } ''
            cd ${self}
            ${command}
            touch $out
          '';
        in
        builtins.mapAttrs lint {
          ruff = "ruff check --no-cache .";
          ruff-format = "ruff format --check --no-cache .";
          pyrefly = "pyrefly check src";
          markdown-lint = "markdownlint-cli2 '**/*.md'";
          markdown-format = "prettier --check '**/*.md'";
        }
      );

      devShells = forAllSystems (
        system:
        let
          pkgs = import nixpkgs { inherit system; };
          python = pythonFor pkgs;
        in
        {
          default = pkgs.mkShell {
            name = "syseng-dev";
            packages = [ python ] ++ linters pkgs;
            # Run the CLI from source: `spec check`, `spec render`, ...
            shellHook = ''
              export PYTHONPATH="$PWD/src''${PYTHONPATH:+:$PYTHONPATH}"
              export PATH="$PWD/bin:$PATH"
            '';
          };
          # The skill evals: Node for the runner, in its own shell to keep the default one small.
          evals = pkgs.mkShell {
            name = "syseng-evals";
            packages = [ python pkgs.nodejs_22 ];
            shellHook = ''
              export PYTHONPATH="$PWD/src''${PYTHONPATH:+:$PYTHONPATH}"
              export PATH="$PWD/bin:$PATH"
            '';
          };
        }
      );
    };
}
