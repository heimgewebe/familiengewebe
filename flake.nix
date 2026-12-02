{
  description = "Familiengewebe sovereign planner";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/fa1373130d5a21c040a47c5dbe1913d59ed91808";
  outputs = { self, nixpkgs }: {
    devShells.x86_64-linux.default = let
      pkgs = import nixpkgs { system = "x86_64-linux"; };
      python = pkgs.python313.withPackages (ps: [ ps.django ps.psycopg ps.python-dateutil ps.icalendar ]);
    in pkgs.mkShell { packages = [ python ]; };
  };
}
