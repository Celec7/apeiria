<script setup lang="ts">
import { computed, onMounted } from "vue";
import { RouterLink } from "vue-router";
import { useApplication } from "@/shared/application";
import { useResource } from "@/shared/composables/useResource";
import { Button } from "@/components/yam3x/button";
import { Chip } from "@/components/yam3x/chips";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ListAction } from "@/components/yam3x/list";
import { createWebToolsApi } from "@/features/webtools/api";
import { providerLabels } from "@/features/webtools/providers";

const app = useApplication();
const webToolsApi = createWebToolsApi(app);
const {
  value: webSettings,
  loading,
  error,
  reload,
} = useResource((signal) => webToolsApi.readSettings(signal), {
  errorMessage: "网页工具设置无法读取",
});

onMounted(() => void reload());

const webStatus = computed(() => {
  if (webSettings.value?.applied === false) return "待重启";
  if (webSettings.value?.applied === null) return "状态未知";
  return "";
});
</script>

<template>
  <div class="content-flow">
    <section class="content-flow-small" aria-labelledby="ai-saved-info-title">
      <Heading
        id="ai-saved-info-title"
        :level="2"
        variant="title"
        size="medium"
      >
        已有资料
      </Heading>
      <List
        variant="segmented"
        class="tonal-list"
        aria-labelledby="ai-saved-info-title"
      >
        <RouterLink
          to="/ai/settings/references/memories"
          custom
          v-slot="{ href, navigate }"
        >
          <ListAction :href="href" @click="navigate">
            记忆
            <template #trailing>
              <Icon class="list-chevron" name="chevron_right" />
            </template>
          </ListAction>
        </RouterLink>
        <RouterLink
          to="/ai/settings/references/history"
          custom
          v-slot="{ href, navigate }"
        >
          <ListAction :href="href" @click="navigate">
            历史对话
            <template #trailing>
              <Icon class="list-chevron" name="chevron_right" />
            </template>
          </ListAction>
        </RouterLink>
      </List>
    </section>

    <section class="content-flow-small" aria-labelledby="ai-tools-title">
      <header class="section-toolbar">
        <Heading id="ai-tools-title" :level="2" variant="title" size="medium">
          外部工具
        </Heading>
        <Button variant="text" :disabled="loading" @click="reload">
          重新读取
        </Button>
      </header>
      <InlineMessage v-if="error" tone="error" announcement="polite">
        {{ error }}
      </InlineMessage>
      <List
        variant="segmented"
        class="tonal-list"
        aria-labelledby="ai-tools-title"
      >
        <RouterLink
          to="/ai/settings/references/web"
          custom
          v-slot="{ href, navigate }"
        >
          <ListAction :href="href" @click="navigate">
            网页搜索与阅读
            <template v-if="loading || webSettings" #supporting-text>
              <dl
                v-if="webSettings?.settings.enabled"
                class="list-row-metadata"
              >
                <div>
                  <dt>搜索</dt>
                  <dd>
                    {{
                      webSettings.settings.search_provider
                        ? providerLabels[webSettings.settings.search_provider]
                        : "未设置"
                    }}
                  </dd>
                </div>
                <div>
                  <dt>阅读</dt>
                  <dd>
                    {{
                      webSettings.settings.reader_provider
                        ? providerLabels[webSettings.settings.reader_provider]
                        : "未设置"
                    }}
                  </dd>
                </div>
              </dl>
              <span v-else-if="webSettings">已关闭</span>
              <span v-else>正在读取…</span>
            </template>
            <template #trailing>
              <span class="tool-row-trailing">
                <Chip v-if="webStatus">{{ webStatus }}</Chip>
                <Icon class="list-chevron" name="chevron_right" />
              </span>
            </template>
          </ListAction>
        </RouterLink>
      </List>
    </section>
  </div>
</template>

<style scoped>
.tool-row-trailing {
  display: flex;
  align-items: center;
  gap: var(--md-sys-spacing-8);
}
</style>
