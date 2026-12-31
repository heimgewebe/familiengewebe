{
  description = "Familiengewebe sovereign planner";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/fa1373130d5a21c040a47c5dbe1913d59ed91808";
  outputs = { self, nixpkgs }: {
    packages.x86_64-linux.family-mcp = let
      pkgs = import nixpkgs { system = "x86_64-linux"; };
      python = pkgs.python313.withPackages (ps: [ ps.mcp ]);
    in pkgs.writeShellScriptBin "family-mcp" ''
      export PYTHONPATH=${self}
      exec ${python}/bin/python -m familiengewebe.family_mcp "$@"
    '';
    packages.x86_64-linux.family-butler = let
      pkgs = import nixpkgs { system = "x86_64-linux"; };
      python = pkgs.python313.withPackages (ps: [ ps.tzdata ]);
    in pkgs.writeShellScriptBin "family-butler" ''
      export PATH="${python}/bin:/run/current-system/sw/bin:$PATH"
      export PYTHONPATH=${self}
      exec ${python}/bin/python -m familiengewebe.butler "$@"
    '';
    devShells.x86_64-linux.default = let
      pkgs = import nixpkgs { system = "x86_64-linux"; };
      python = pkgs.python313.withPackages (ps: [
        ps.django ps.psycopg ps.python-dateutil
        (ps.buildPythonPackage {
          pname = "icalendar";
          version = "7.3.2";
          format = "wheel";
          src = pkgs.fetchurl {
            url = "https://files.pythonhosted.org/packages/a5/f9/ececbb7618626dd6f70603d2b8d6faa39d7c81631b434fa242288ede4719/icalendar-7.3.2-py3-none-any.whl";
            sha256 = "f95ce4ff8f41d8ad9ca253a676ef40c672abd3774458d197c215055a0d805cc4";
          };
          dependencies = [ ps.python-dateutil ps.tzdata ];
          pythonImportsCheck = [ "icalendar" ];
        })
      ]);
    in pkgs.mkShell { packages = [ python pkgs.postgresql_17 ]; };
  };
}
