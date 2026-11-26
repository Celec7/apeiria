import vue from "eslint-plugin-vue";
import ts from "typescript-eslint";
export default ts.config(
  { ignores: ["dist/**", "node_modules/**"] },
  ...ts.configs.recommended,
  ...vue.configs["flat/essential"],
  {
    files: ["**/*.vue"],
    languageOptions: { parserOptions: { parser: ts.parser } },
  },
  {
    rules: {
      "@typescript-eslint/no-unused-vars": [
        "error",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
    },
  },
  {
    files: ["src/components/yam3x/**/*.vue"],
    rules: { "vue/multi-word-component-names": "off" },
  },
  {
    files: ["src/app/pages/**/*.vue", "src/features/**/*.vue"],
    ignores: ["src/features/auth/SignIn.vue"],
    rules: {
      "vue/no-restricted-html-elements": [
        "error",
        {
          element: "main",
          message:
            "App.vue owns the single main landmark; use a div or section here.",
        },
      ],
    },
  },
  {
    files: ["src/**/*.{ts,vue}"],
    rules: {
      "no-restricted-syntax": [
        "error",
        {
          selector:
            "CallExpression[callee.property.name=/^toLocale(String|DateString|TimeString)$/][arguments.length=0]",
          message:
            "Use the shared zh-CN formatters in src/shared/lib/format.ts.",
        },
      ],
    },
  },
  {
    files: ["src/**/*.vue"],
    rules: {
      "vue/no-restricted-syntax": [
        "error",
        {
          selector:
            "CallExpression[callee.property.name=/^toLocale(String|DateString|TimeString)$/][arguments.length=0]",
          message:
            "Use the shared zh-CN formatters in src/shared/lib/format.ts.",
        },
      ],
    },
  },
);
