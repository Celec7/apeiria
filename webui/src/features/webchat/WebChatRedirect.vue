<script setup lang="ts">
import { onMounted, ref } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { useApplication } from "@/shared/application";
import { createWebChatConversationsApi } from "./conversations-api";
import { Button } from "@/components/yam3x/button";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
const route = useRoute(),
  router = useRouter(),
  conversationsApi = createWebChatConversationsApi(useApplication());
const error = ref("");
onMounted(async () => {
  const id = typeof route.params.id === "string" ? route.params.id : "";
  if (!id) {
    await router.replace("/messages").catch(() => undefined);
    return;
  }
  try {
    const conversation = await conversationsApi.read(id);
    await router
      .replace(`/messages/${conversation.channel_id}`)
      .catch(() => undefined);
  } catch (failure) {
    error.value =
      failure instanceof Error ? failure.message : "WebChat 对话无法打开";
  }
});
</script>
<template>
  <div class="conversation-redirect">
    <Heading :level="1" variant="title" size="large">WebChat</Heading>
    <InlineMessage v-if="error" tone="error" announcement="polite">
      {{ error }}
      <template #actions>
        <RouterLink to="/messages" custom v-slot="{ href, navigate }">
          <Button :href="href" variant="text" @click="navigate"
            >打开会话</Button
          >
        </RouterLink>
      </template>
    </InlineMessage>
    <p v-else role="status">正在打开会话…</p>
  </div>
</template>
