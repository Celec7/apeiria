<script setup lang="ts">
import { onScopeDispose, ref } from "vue";
import { Heading } from "@/components/yam3x/heading";
import { Card } from "@/components/yam3x/card";
import { FormField } from "@/components/yam3x/form-field";
import { Button } from "@/components/yam3x/button";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { useApplication } from "@/shared/application";
const app = useApplication();
const username = ref("admin");
const password = ref("");
const busy = ref(false);
const error = ref("");
const lifetime = new AbortController();
async function submit() {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await app.login(username.value, password.value, lifetime.signal);
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "无法登录";
  } finally {
    password.value = "";
    if (!lifetime.signal.aborted) busy.value = false;
  }
}
onScopeDispose(() => {
  lifetime.abort();
  password.value = "";
});
</script>
<template>
  <main class="authentication-layout">
    <div class="authentication-content">
      <Heading :level="1" variant="headline" size="large">Apeiria</Heading>
      <InlineMessage
        v-if="app.sessionNotice.value === 'password-changed'"
        tone="info"
        >密码已修改，请重新登录。</InlineMessage
      >
      <InlineMessage
        v-if="app.sessionNotice.value === 'password-unconfirmed'"
        tone="warning"
        announcement="polite"
        >密码修改结果未确认，请尝试使用新密码登录核对。</InlineMessage
      >
      <Card variant="outlined">
        <form class="content-flow" @submit.prevent="submit">
          <FormField float-label="always" width="100%" label="用户名"
            ><input
              v-model="username"
              autocomplete="username"
              name="username"
              required
              :disabled="busy"
          /></FormField>
          <FormField float-label="always" width="100%" label="密码"
            ><input
              v-model="password"
              type="password"
              autocomplete="current-password"
              name="password"
              required
              :disabled="busy"
          /></FormField>
          <InlineMessage v-if="error" tone="error" announcement="assertive">{{
            error
          }}</InlineMessage>
          <div class="action-row">
            <Button type="submit" :disabled="busy">{{
              busy ? "正在登录…" : "登录"
            }}</Button>
          </div>
        </form>
      </Card>
    </div>
  </main>
</template>
