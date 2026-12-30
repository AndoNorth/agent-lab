# Dev shell for the Python (python/) and TypeScript (web/) code only. Infra (docker, n8n, temporal)
# does not need nix. Optional: CI and scripts/check.sh work without it.
{
  description = "agent-lab Python and web dev shell with git hooks";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs?ref=nixpkgs-unstable";
    git-hooks = {
      url = "github:cachix/git-hooks.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = {
    self,
    nixpkgs,
    git-hooks,
  }: let
    systems = ["x86_64-linux" "aarch64-linux" "aarch64-darwin"];
    forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f system nixpkgs.legacyPackages.${system});

    mkHooks = system: pkgs: let
      # Hooks run from `git commit` in any terminal, not only inside the shell, so each entry pins the
      # tools it needs on PATH. Python must be 3.12 (the version CI and the lock file use) and uv must
      # not download another one.
      tools = [pkgs.uv pkgs.python312 pkgs.nodejs_24];
      entry = name: body:
        builtins.toString (pkgs.writeShellScript name ''
          export PATH=${pkgs.lib.makeBinPath tools}:"$PATH"
          export UV_PYTHON_DOWNLOADS=never
          ${body}
        '');
      # The same tools as scripts/check.sh: the project's own ruff (uv.lock) and vp (web/node_modules).
      ruff = cmd: entry "ruff-${cmd}" ''exec uv run --frozen --project python ruff ${cmd} "$@"'';
      vp = cmd:
        entry "vp-${cmd}" ''
          if [ ! -x web/node_modules/.bin/vp ]; then
            echo "web/node_modules is missing: run 'cd web && npm ci' once." >&2
            exit 1
          fi
          cd web
          exec node_modules/.bin/vp ${cmd} $(printf '%s\n' "$@" | sed 's#^web/##')
        '';
    in
      git-hooks.lib.${system}.run {
        src = ./.;
        package = pkgs.prek;
        # Installed by the shellHook below: git-hooks.nix's own installer rewrites core.hooksPath and
        # prints errors when the checkout is a git worktree.
        install.enable = false;
        hooks = {
          # Hygiene (pre-commit only, the pre-push stage is the check.sh gate below)
          trim-trailing-whitespace = {
            enable = true;
            stages = ["pre-commit"];
          };
          check-merge-conflicts = {
            enable = true;
            stages = ["pre-commit"];
            # Without this it only looks while a merge is in progress, not for markers in a normal commit.
            args = ["--assume-in-merge"];
          };
          check-added-large-files = {
            enable = true;
            stages = ["pre-commit"];
          };

          # pre-commit: staged files only
          ruff-format = {
            enable = true;
            name = "ruff format";
            entry = ruff "format";
            files = "^python/.*\\.pyi?$";
          };
          ruff-check = {
            enable = true;
            name = "ruff check";
            entry = ruff "check";
            files = "^python/.*\\.pyi?$";
          };
          vp-fmt = {
            enable = true;
            name = "vp fmt";
            entry = vp "fmt";
            files = "^web/.*\\.(ts|tsx|js|jsx|mjs|cjs|json|css|html)$";
            excludes = ["^web/package-lock\\.json$"];
          };
          vp-lint = {
            enable = true;
            name = "vp lint";
            entry = vp "lint";
            files = "^web/.*\\.(ts|tsx|js|jsx|mjs|cjs)$";
          };

          # pre-push: the whole fast gate, so a push cannot carry a failing check
          check = {
            enable = true;
            name = "scripts/check.sh";
            entry = entry "check" "exec scripts/check.sh";
            stages = ["pre-push"];
            pass_filenames = false;
            always_run = true;
            require_serial = true;
          };
        };
      };
  in {
    devShells = forAllSystems (system: pkgs: let
      hooks = mkHooks system pkgs;
    in {
      default = pkgs.mkShellNoCC {
        # The hooks pin their own tools by store path, so none of their packages go on PATH here
        # (they would leak a Python 3.14 PYTHONPATH into the 3.12 venv).
        packages = [
          pkgs.python312
          pkgs.uv
          pkgs.ruff
          pkgs.nodejs_24
          pkgs.prek
        ];
        # uv must use the Python above, not download its own (it would not run on NixOS).
        env.UV_PYTHON_DOWNLOADS = "never";
        # Link the hook config into this checkout and install the shims into the shared hooks dir, so
        # every worktree gets them. A worktree that never entered the shell has no config and its
        # hooks do nothing (--allow-missing-config), they never block a commit.
        shellHook = ''
          if top=$(git rev-parse --show-toplevel 2>/dev/null) \
            && [ "$(readlink "$top/.pre-commit-config.yaml")" != ${hooks.config.configFile} ]; then
            ${pkgs.prek}/bin/prek -C "$top" install --allow-missing-config -c .pre-commit-config.yaml -t pre-commit -t pre-push \
              && ln -sfn ${hooks.config.configFile} "$top/.pre-commit-config.yaml"
          fi
          # The verify-owed hooks are plain git config, registered beside prek's.
          if top=$(git rev-parse --show-toplevel 2>/dev/null) && [ -x "$top/scripts/install-hooks.sh" ]; then
            "$top/scripts/install-hooks.sh" >/dev/null || true
          fi
        '';
      };
    });

    # `nix flake check`: the shell builds. The hooks are not a check, they run uv and npm on the network.
    checks = forAllSystems (system: _: {devShell = self.devShells.${system}.default;});

    formatter = forAllSystems (_: pkgs: pkgs.alejandra);
  };
}
