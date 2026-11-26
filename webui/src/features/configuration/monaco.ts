/** Load only the editor features used by advanced YAML configuration. */
import "monaco-editor/nls/lang/zh-cn";
import * as monaco from "monaco-editor/editor";
import "monaco-editor/features/codicon/register";
import "monaco-editor/features/find/register";
import "monaco-editor/features/folding/register";
import "monaco-editor/features/bracketMatching/register";
import "monaco-editor/features/clipboard/register";
import "monaco-editor/features/indentation/register";
import "monaco-editor/features/comment/register";
import "monaco-editor/features/toggleTabFocusMode/register";
import "monaco-editor/languages/definitions/yaml/register";
import EditorWorker from "monaco-editor/editor/editor.worker.js?worker";

self.MonacoEnvironment = { getWorker: () => new EditorWorker() };
export { monaco };
