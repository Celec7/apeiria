<script setup lang="ts">
import { onScopeDispose, ref } from "vue";
import { useApplication } from "@/shared/application";
import { useAppearance } from "@/shared/appearance";
import type { ColorMode } from "@/lib/yam3x/theme/types";
import { HttpError } from "@/shared/http";
import { focusFirstInvalid } from "@/shared/lib/focus";
import { createAuthApi } from "@/features/auth/api";
import { Heading } from "@/components/yam3x/heading";
import { FormField } from "@/components/yam3x/form-field";
import { Select } from "@/components/yam3x/select";
import { Option } from "@/components/yam3x/option";
import { Button } from "@/components/yam3x/button";
import { InlineMessage } from "@/components/yam3x/inline-message";
const app = useApplication(),
  appearance = useAppearance();
const authApi = createAuthApi(app);
const current = ref(""),
  password = ref(""),
  confirmation = ref(""),
  error = ref("");
const busy = ref(false);
const lifetime = new AbortController();
async function changePassword() {
  if (busy.value) return;
  if (password.value !== confirmation.value) {
    error.value = "两次输入的新密码不一致";
    void focusFirstInvalid();
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    await authApi.changePassword(
      current.value,
      password.value,
      lifetime.signal,
    );
    if (lifetime.signal.aborted) return;
    app.expire("password-changed");
  } catch (failure) {
    if (lifetime.signal.aborted) return;
    if (
      !(failure instanceof HttpError) ||
      failure.status === 0 ||
      failure.status >= 500
    ) {
      app.expire("password-unconfirmed");
    } else error.value = failure.message;
  } finally {
    current.value = "";
    password.value = "";
    confirmation.value = "";
    if (!lifetime.signal.aborted) busy.value = false;
  }
}
onScopeDispose(() => {
  lifetime.abort();
  current.value = "";
  password.value = "";
  confirmation.value = "";
});
</script>
<template>
  <div class="account-layout">
    <section class="content-flow" aria-labelledby="appearance-title">
      <Heading id="appearance-title" :level="2" variant="headline" size="small"
        >外观</Heading
      >
      <FormField float-label="always" label="配色模式" width="100%"
        ><Select
          :model-value="appearance.settings.value.mode"
          @update:model-value="
            appearance.update({ mode: String($event) as ColorMode })
          "
          ><Option value="system" label="跟随系统" /><Option
            value="light"
            label="浅色" /><Option value="dark" label="深色" /></Select
      ></FormField>
      <FormField float-label="always" label="界面密度" width="100%"
        ><Select
          :model-value="String(appearance.settings.value.density)"
          @update:model-value="
            appearance.update({ density: Number($event) as 0 | -1 | -2 })
          "
          ><Option value="0" label="标准" /><Option
            value="-1"
            label="紧凑" /><Option value="-2" label="更紧凑" /></Select
      ></FormField>
      <FormField float-label="always" label="主题源颜色" width="100%"
        ><input
          type="color"
          :value="appearance.settings.value.color"
          @input="
            appearance.update({
              color: ($event.target as HTMLInputElement).value,
            })
          "
      /></FormField>
    </section>
    <section class="content-flow" aria-labelledby="password-title">
      <Heading id="password-title" :level="2" variant="headline" size="small"
        >修改密码</Heading
      >
      <p class="type-body-medium">
        当前账户：{{
          app.account.value?.username
        }}。修改成功后，所有会话需要重新登录。
      </p>
      <form class="content-flow" @submit.prevent="changePassword">
        <FormField float-label="always" label="当前密码" width="100%"
          ><input
            v-model="current"
            type="password"
            name="current-password"
            autocomplete="current-password"
            required
            :disabled="busy"
        /></FormField>
        <FormField
          float-label="always"
          label="新密码"
          width="100%"
          hint="8 至 1024 个字符。"
          ><input
            v-model="password"
            type="password"
            name="new-password"
            autocomplete="new-password"
            required
            minlength="8"
            maxlength="1024"
            :disabled="busy"
        /></FormField>
        <FormField float-label="always" label="确认新密码" width="100%"
          ><input
            v-model="confirmation"
            type="password"
            name="confirm-password"
            autocomplete="new-password"
            required
            minlength="8"
            maxlength="1024"
            :disabled="busy"
        /></FormField>
        <InlineMessage
          v-if="error"
          tone="error"
          announcement="polite"
          data-error-summary
          tabindex="-1"
          >{{ error }}</InlineMessage
        >
        <div class="action-row">
          <Button type="submit" :disabled="busy">{{
            busy ? "正在修改…" : "修改密码"
          }}</Button>
        </div>
      </form>
    </section>
  </div>
</template>
