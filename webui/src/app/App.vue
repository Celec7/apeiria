<script setup lang="ts">
import { computed, nextTick, onScopeDispose, provide, ref, watch } from "vue";
import { scrollPositionsKey } from "@/shared/navigation";
import { RouterLink, RouterView, useRoute, useRouter } from "vue-router";
import {
  NavigationRail,
  type NavigationRailItem,
} from "@/components/yam3x/navigation-rail";
import {
  NavigationBar,
  NavigationBarItem,
} from "@/components/yam3x/navigation-bar";
import { draftsKey, type Drafts } from "@/shared/drafts";
import { restartKey, type Restart } from "@/shared/restart";
import RestartDialog from "./components/RestartDialog.vue";
import LeaveDialog from "@/shared/components/LeaveDialog.vue";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { IconButton } from "@/components/yam3x/icon-button";
import { Button } from "@/components/yam3x/button";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { LocaleProvider } from "@/components/yam3x/localization";
import { Menu, type MenuItem } from "@/components/yam3x/menu";
import { applicationKey, type Application } from "@/shared/application";
import { layoutKey } from "@/shared/layout";
import { createWindowLayout } from "./windowLayout";
import {
  activeArea,
  activeDestination,
  areas,
  workspaceTitle,
} from "./navigation";
const props = defineProps<{
  application: Application;
  drafts: Drafts;
  restart: Restart;
}>();
const app = props.application;
provide(applicationKey, app);
provide(draftsKey, props.drafts);
provide(restartKey, props.restart);
const pageEpoch = ref(0),
  reloadPending = ref(false),
  refreshingPage = ref(false);
const restartDialog = ref<InstanceType<typeof RestartDialog>>();
async function refreshPage() {
  if (refreshingPage.value) return;
  refreshingPage.value = true;
  try {
    if ((await props.drafts.leave()) && alive) {
      pageEpoch.value++;
      reloadPending.value = false;
    }
  } finally {
    refreshingPage.value = false;
  }
}
watch(props.restart.confirmed, () => {
  reloadPending.value = true;
  void refreshPage();
});
watch(props.restart.reviewRequested, () => {
  void restartDialog.value?.review();
});
const route = useRoute();
const router = useRouter();
const error = ref("");
const failedRoute = ref("");
const retryingRoute = ref(false);
const releaseRouteError = router.onError((_failure, to) => {
  failedRoute.value = to.fullPath;
});
const releaseRouteSuccess = router.afterEach((_to, _from, failure) => {
  if (!failure) failedRoute.value = "";
});
async function retryRoute() {
  if (!failedRoute.value || retryingRoute.value) return;
  retryingRoute.value = true;
  try {
    await router.push(failedRoute.value).catch(() => undefined);
  } finally {
    retryingRoute.value = false;
  }
}

const workspace = ref<HTMLElement>();
const scrollPositions = new Map<string, number>();
provide(scrollPositionsKey, scrollPositions);
watch(
  () => app.account.value,
  () => scrollPositions.clear(),
);
let menuTrigger: HTMLElement | undefined;
function rememberTrigger(event: Event) {
  if (event.currentTarget instanceof HTMLElement)
    menuTrigger = event.currentTarget;
}
watch(
  () => route.fullPath,
  (_path, previousPath) => {
    if (workspace.value) {
      scrollPositions.delete(previousPath);
      scrollPositions.set(previousPath, workspace.value.scrollTop);
      if (scrollPositions.size > 100)
        scrollPositions.delete(scrollPositions.keys().next().value!);
    }
  },
);
watch(
  () => route.fullPath,
  (path) => {
    if (workspace.value)
      workspace.value.scrollTop = scrollPositions.get(path) || 0;
  },
  { flush: "post" },
);
let alive = true;
function skipToWorkspace(event: Event) {
  event.preventDefault();
  workspace.value?.focus();
}
const windowLayout = createWindowLayout();
provide(layoutKey, windowLayout);
const { desktop, expandedRail: canExpandRail } = windowLayout;
const wideRailOpen = ref(true);
const expandedRail = computed(() => canExpandRail.value && wideRailOpen.value);
const area = computed(() => activeArea(route));
const destination = computed(() => activeDestination(route));
const title = computed(() => workspaceTitle(route));
const fullHeight = computed(() => Boolean(route.meta.fullHeight));
const extensionDetail = computed(
  () => route.meta.localTitle && (route.params.package || route.params.module),
);
const railItems = computed(() =>
  areas.map((region) => ({
    value: region.value,
    label: region.label,
    href: router.resolve(region.path).href,
    icon: region.icon,
    children:
      region === area.value
        ? region.pages.map((page) => ({
            value: page.path,
            label: page.label,
            href: router.resolve(page.path).href,
          }))
        : undefined,
  })),
);
const railSelected = computed(
  () =>
    (expandedRail.value && destination.value?.path) || area.value?.value || "",
);
const subpages = computed<MenuItem[]>(() =>
  (area.value?.pages ?? []).map((page) => ({
    value: page.path,
    label: page.label,
    href: router.resolve(page.path).href,
    type: "radio",
    group: "page",
  })),
);
const subpageSelection = computed(() => ({
  page: destination.value?.path ?? "",
}));
const menu: MenuItem[] = [
  { value: "restart", label: "重启应用" },
  { value: "application-divider", type: "divider" },
  { value: "account", label: "账户外观" },
  { value: "separator", type: "divider" },
  { value: "logout", label: "退出登录" },
];
function navigate(item: NavigationRailItem, event: Event) {
  event.preventDefault();
  void router.push(item.href.slice(1)).catch(() => undefined);
}
async function action(item: MenuItem) {
  if (item.value === "restart") {
    // Close the menu and focus its trigger before the dialog captures focus.
    await nextTick();
    await nextTick();
    if (menuTrigger?.isConnected) menuTrigger.focus();
    await restartDialog.value?.review();
    return;
  }
  if (item.value === "account") {
    await router.push("/account").catch(() => undefined);
    return;
  }
  if (item.value !== "logout") return;
  error.value = "";
  if (!(await props.drafts.leave())) return;
  try {
    await app.logout();
  } catch (failure) {
    if (alive)
      error.value = failure instanceof Error ? failure.message : "退出未完成";
  }
}
async function reconnect() {
  await app.restore();
}
watch(app.account, (value, previous) => {
  if (value && route.name === "login") {
    const target = route.query.returnTo;
    void router
      .replace(
        typeof target === "string" &&
          target.startsWith("/") &&
          !target.startsWith("//") &&
          !target.startsWith("/login")
          ? target
          : "/run/overview",
      )
      .catch(() => undefined);
  }
  if (value === null) {
    props.drafts.reset();
    props.restart.stop();
  } else if (value && !previous && props.restart.pending.value)
    props.restart.check();
  if (value === null && previous && route.name !== "login")
    void router
      .replace({ name: "login", query: { returnTo: route.fullPath } })
      .catch(() => undefined);
});
function beforeUnload(event: BeforeUnloadEvent) {
  if (!props.drafts.dirty.value) return;
  event.preventDefault();
  event.returnValue = "";
}
window.addEventListener("beforeunload", beforeUnload);
onScopeDispose(() => {
  alive = false;
  releaseRouteError();
  releaseRouteSuccess();
  window.removeEventListener("beforeunload", beforeUnload);
});
</script>
<template>
  <LocaleProvider locale="zh-CN">
    <main v-if="app.account.value === undefined" class="authentication-layout">
      <div class="authentication-content">
        <Heading :level="1" variant="headline" size="large">Apeiria</Heading>
        <InlineMessage
          v-if="app.error.value"
          tone="error"
          announcement="assertive"
          title="登录状态未知"
        >
          {{ app.error.value }}
          <template #actions><Button @click="reconnect">重连</Button></template>
        </InlineMessage>
        <p v-else role="status">正在连接…</p>
      </div>
    </main>
    <main
      v-else-if="!app.account.value && route.name !== 'login'"
      class="authentication-layout"
    >
      <div class="authentication-content">
        <Heading :level="1" variant="headline" size="large">Apeiria</Heading>
        <p role="status">会话已结束</p>
        <RouterLink
          :to="{ name: 'login' }"
          custom
          v-slot="{ href, navigate: follow }"
        >
          <Button :href="href" @click="follow">登录</Button>
        </RouterLink>
      </div>
    </main>
    <RouterView v-else-if="!app.account.value" />

    <div v-else class="management-shell">
      <a class="skip-link" href="#workspace" @click="skipToWorkspace"
        >跳到主要内容</a
      >
      <header class="management-header">
        <RouterLink
          to="/run/overview"
          custom
          v-slot="{ href, navigate: follow }"
        >
          <Button
            :href="href"
            variant="text"
            aria-label="Apeiria 运行概览"
            @click="follow"
          >
            <template #icon><Icon name="deployed_code" /></template>
            Apeiria
          </Button>
        </RouterLink>
        <div class="management-header-actions">
          <Menu :items="menu" label="账户菜单" @select="action">
            <template #trigger="{ triggerProps }">
              <IconButton
                v-bind="triggerProps"
                variant="standard"
                :aria-label="`${app.account.value.username} 的应用菜单`"
                @click="rememberTrigger"
                @keydown="rememberTrigger"
                ><Icon name="account_circle"
              /></IconButton>
            </template>
          </Menu>
        </div>
      </header>

      <div class="management-workbench">
        <NavigationRail
          v-if="desktop"
          :model-value="railSelected"
          :items="railItems"
          :mode="expandedRail ? 'expanded' : 'collapsed'"
          :expanded="expandedRail"
          density="compact"
          :show-menu="canExpandRail"
          label="管理导航"
          divider
          @update:expanded="wideRailOpen = $event ?? true"
          @beforeinput="navigate"
        >
          <template #icon="{ item, selected }">
            <Icon
              :name="railItems.find((link) => link.value === item.value)?.icon"
              :filled="selected"
            />
          </template>
        </NavigationRail>
        <main
          id="workspace"
          ref="workspace"
          class="workspace-scroll"
          tabindex="-1"
          :aria-label="String(title)"
        >
          <div
            class="workspace-frame"
            :class="{ 'workspace-frame--chat': fullHeight }"
          >
            <div v-if="!fullHeight" class="workspace-heading">
              <Heading
                v-if="!route.meta.localTitle"
                :level="1"
                variant="headline"
                size="large"
                >{{ title }}</Heading
              >
              <Menu
                v-if="!expandedRail && !extensionDetail && subpages.length > 1"
                :items="subpages"
                :selected="subpageSelection"
                label="区域页面"
              >
                <template #trigger="{ triggerProps }">
                  <Button
                    v-bind="triggerProps"
                    variant="text"
                    aria-label="切换页面"
                  >
                    切换页面<template #icon><Icon name="expand_more" /></template>
                  </Button>
                </template>
              </Menu>
            </div>
            <InlineMessage
              v-if="failedRoute"
              tone="error"
              announcement="polite"
              title="页面资源无法加载"
            >
              <template #actions>
                <Button
                  variant="text"
                  :disabled="retryingRoute"
                  @click="retryRoute"
                  >重试</Button
                >
              </template>
            </InlineMessage>
            <InlineMessage v-if="restart.message.value" tone="info">
              {{ restart.message.value }}
              <template v-if="restart.pending.value" #actions>
                <Button
                  variant="text"
                  :disabled="restart.busy.value"
                  @click="restart.check"
                  >核对重启</Button
                >
              </template>
            </InlineMessage>
            <InlineMessage v-if="error" tone="error" announcement="polite">{{
              error
            }}</InlineMessage>
            <Button
              v-if="reloadPending"
              variant="outlined"
              :disabled="refreshingPage"
              @click="refreshPage"
            >
              重载页面
            </Button>
            <RouterView :key="pageEpoch" />
          </div>
        </main>
      </div>

      <div v-if="!desktop" class="management-bottom">
        <NavigationBar
          :model-value="area?.value"
          layout="auto"
          fit-horizontal
          label="管理导航"
          @navigate="navigate"
        >
          <NavigationBarItem
            v-for="entry in areas"
            :key="entry.value"
            :value="entry.value"
            :label="entry.label"
            :href="router.resolve(entry.path).href"
            ><template #icon="{ selected }"
              ><Icon :name="entry.icon" :filled="selected" /></template
          ></NavigationBarItem>
        </NavigationBar>
      </div>
      <RestartDialog
        ref="restartDialog"
        :restart="restart"
        :before-restart="drafts.leave"
      />
    </div>
    <LeaveDialog :drafts="drafts" />
  </LocaleProvider>
</template>
