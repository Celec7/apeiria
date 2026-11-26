import { createApp, watch } from "vue";
import { createChatState, chatKey } from "@/features/webchat/state";
import App from "./app/App.vue";
import { createApplication } from "./app/application";
import { createRestart } from "./app/restart";
import { createDrafts } from "@/shared/drafts";
import { createAppRouter } from "./app/router";
import { createAppearance } from "./app/appearance";
import { appearanceKey } from "@/shared/appearance";
import "./yam3x.css";
import "./app/layout.css";
import "./app/workspace.css";
const appearance = createAppearance(document.documentElement);
const application = createApplication();
const chat = createChatState(application);
const stopChatWatch = watch(
  application.account,
  (value) => {
    if (value === null) chat.stop();
  },
  { flush: "sync" },
);
const restart = createRestart(application);
const drafts = createDrafts();
const router = createAppRouter(application, drafts);
const app = createApp(App, { application, drafts, restart });
app.provide(appearanceKey, appearance);
app.provide(chatKey, chat);
app.use(router).mount("#app");
if (import.meta.hot)
  import.meta.hot.dispose(() => {
    stopChatWatch();
    chat.stop();
    drafts.reset();
    app.unmount();
    application.dispose();
    restart.dispose();
    appearance.dispose();
  });
