import globals from "globals";
const songcut = Object.fromEntries(["SongcutLayout","SongcutVinylTheme","SongcutHydrogenTheme","SongcutCenterRecord","SongcutVideoFrame","SongcutLyrics","SongcutFlowTextCache","SongcutBackgroundTiming","SongcutLyricContrast","SongcutLayoutPresets"].map(n=>[n,"readonly"]));
const rules = { "no-undef": "error", "no-unused-vars": ["error", { args: "none", caughtErrors: "none" }], "no-redeclare": "error", "no-dupe-keys": "error", "no-unreachable": "error", "no-const-assign": "error" };
export default [
  { files: ["web/js/app/**/*.js"], languageOptions: { sourceType: "module", ecmaVersion: 2024, globals: { ...globals.browser, ...songcut } }, rules },
  { files: ["web/js/lib/**/*.js"], languageOptions: { sourceType: "script", ecmaVersion: 2024, globals: { ...globals.browser, ...globals.node, ...songcut } }, rules },
  { files: ["tests/**/*.js"], languageOptions: { sourceType: "commonjs", ecmaVersion: 2024, globals: { ...globals.node, ...globals.browser } }, rules },
];
