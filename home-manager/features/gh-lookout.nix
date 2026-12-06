{
  inputs,
  system,
  ...
}:
let
  gh-lookout = inputs.gh-lookout.packages.${system}.default;
in
{
  programs.gh.extensions = [ gh-lookout ];
}
