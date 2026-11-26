<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from "vue";
import { useApplication } from "@/shared/application";
import { formatDateTime } from "@/shared/lib/format";
import { Chip } from "@/components/yam3x/chips";
import { Descriptions } from "@/components/yam3x/descriptions";
import { Button } from "@/components/yam3x/button";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { ListOption, SelectionList } from "@/components/yam3x/list";
import {
  createSuperusersApi,
  type ClaimStatus,
  type SuperusersSnapshot,
  type SuperuserSubject,
} from "@/features/superusers/api";

const app = useApplication();
const superusersApi = createSuperusersApi(app);
const snapshot = ref<SuperusersSnapshot>();
const claim = ref<ClaimStatus>();
const claimLabels: Readonly<Record<string, string>> = {
  absent: "未生成",
  active: "待认领",
  bound: "已绑定",
  expired: "已过期",
  revoked: "已撤销",
  claimed: "已认领",
};
const claimToken = ref("");
const candidates = ref<SuperuserSubject[]>([]);
const query = ref("");
const selectedCandidate = ref("");
const manualIdentity = ref("");
const error = ref("");
const notice = ref("");
const busy = ref(false);
const loading = ref(false);
const lifetime = new AbortController();
let searchGeneration = 0;
/** Format one platform-scoped identity used by both search and grant controls. */
const identity = (item: SuperuserSubject) => `${item.platform}:${item.id}`;
const chosen = computed(() =>
  candidates.value.find((item) => identity(item) === selectedCandidate.value),
);
const manualTarget = computed(() => manualIdentity.value.trim());
const granted = computed(() => new Set(snapshot.value?.identities || []));

/** Read configured grants and the private claim token state. */
async function load() {
  loading.value = true;
  error.value = "";
  try {
    snapshot.value = await superusersApi.read(lifetime.signal);
    claim.value = await superusersApi.readClaim(lifetime.signal);
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "授权状态无法读取";
  } finally {
    if (!lifetime.signal.aborted) loading.value = false;
  }
}
/** Issue a token and keep its one-time cleartext only in this page state. */
async function generateClaim() {
  error.value = "";
  claimToken.value = "";
  try {
    const result = await superusersApi.generateClaim(lifetime.signal);
    claimToken.value = result.token;
    claim.value = {
      state: "active",
      expires_at: result.expires_at,
      identity: null,
    };
  } catch (failure) {
    error.value =
      failure instanceof Error ? failure.message : "口令生成结果未确认";
    await refreshClaim();
  }
}
/** Revoke the active claim token and verify the state if the write is uncertain. */
async function revokeClaim() {
  error.value = "";
  claimToken.value = "";
  try {
    claim.value = await superusersApi.revokeClaim(lifetime.signal);
  } catch (failure) {
    error.value =
      failure instanceof Error ? failure.message : "口令撤销结果未确认";
    await refreshClaim();
  }
}
/** Refresh claim state without discarding the last successful observation. */
async function refreshClaim() {
  try {
    claim.value = await superusersApi.readClaim(lifetime.signal);
  } catch {
    /* Keep the last known claim observation for an explicit later refresh. */
  }
}
/** Search locally observed users as candidates; searching never grants access. */
async function search() {
  const generation = ++searchGeneration;
  error.value = "";
  try {
    const result = await superusersApi.readSubjects(
      query.value,
      lifetime.signal,
    );
    if (lifetime.signal.aborted || generation !== searchGeneration) return;
    candidates.value = result.items;
    if (!chosen.value) selectedCandidate.value = "";
  } catch (failure) {
    if (!lifetime.signal.aborted && generation === searchGeneration)
      error.value =
        failure instanceof Error ? failure.message : "本地人员记录无法读取";
  }
}
/** Persist one grant or revocation against the revision currently displayed. */
async function change(value: string, operation: "grant" | "revoke") {
  if (!snapshot.value || busy.value) return;
  busy.value = true;
  error.value = "";
  notice.value = "";
  try {
    const result = await superusersApi.change(
      value,
      operation,
      snapshot.value.revision,
      lifetime.signal,
    );
    snapshot.value = result;
    notice.value =
      operation === "grant"
        ? "授权已保存并立即生效。"
        : "撤权已保存并立即生效。";
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : "变更结果未确认";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}
onMounted(async () => {
  await load();
  await search();
});
onScopeDispose(() => {
  claimToken.value = "";
  lifetime.abort();
});
</script>

<template>
  <section class="content-flow">
    <Heading :level="2" variant="headline" size="small">超级用户</Heading>

    <InlineMessage
      v-if="snapshot && !snapshot.applied"
      tone="warning"
      announcement="polite"
    >
      文件中已保存的授权与当前运行快照不一致，请重新读取核对。
    </InlineMessage>
    <InlineMessage v-if="notice" tone="success" announcement="polite">{{
      notice
    }}</InlineMessage>
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <div class="content-flow-small">
      <Heading :level="2" variant="title" size="small">当前授权</Heading>
      <ul v-if="snapshot?.identities.length" class="content-flow-small">
        <li v-for="item in snapshot.identities" :key="item">
          <span>{{ item }}</span>
          <Chip>{{ snapshot.applied ? "已应用" : "待核对" }}</Chip>
          <Button
            variant="text"
            :disabled="busy"
            @click.stop="change(item, 'revoke')"
            >撤销</Button
          >
        </li>
      </ul>
      <p v-else class="type-body-medium">
        {{ loading ? "正在读取…" : "尚无授权身份" }}
      </p>
    </div>
    <div class="content-flow-small">
      <Heading :level="2" variant="title" size="small"
        >从本地记录选择人员</Heading
      >
      <form class="content-flow-small" @submit.prevent="search">
        <FormField float-label="always" label="名称或平台 ID" width="100%">
          <input
            v-model="query"
            type="search"
            name="superuser-query"
            autocomplete="off"
            autocapitalize="none"
            spellcheck="false"
            maxlength="256"
          />
        </FormField>
        <div><Button type="submit" variant="outlined">搜索</Button></div>
      </form>
      <p v-if="!candidates.length" class="type-body-medium">
        没有本地匹配人员；也可手动输入完整平台身份。
      </p>
      <SelectionList v-else v-model="selectedCandidate" label="本地已知人员">
        <ListOption
          v-for="item in candidates"
          :key="identity(item)"
          :value="identity(item)"
        >
          {{ item.name || item.id }}
          <template #supporting-text
            >{{ item.platform }} · Bot {{ item.bot }} · {{ item.id }}</template
          >
        </ListOption>
      </SelectionList>
      <div v-if="chosen">
        <Button
          :disabled="busy || granted.has(selectedCandidate)"
          @click="change(selectedCandidate, 'grant')"
          >授予 {{ selectedCandidate }}</Button
        >
      </div>
    </div>
    <div class="content-flow-small">
      <Heading :level="2" variant="title" size="small">手动输入</Heading>
      <FormField
        float-label="always"
        label="完整平台身份，例如 onebot.v11:10001"
        width="100%"
      >
        <input
          v-model="manualIdentity"
          name="superuser-identity"
          autocomplete="off"
          autocapitalize="none"
          spellcheck="false"
        />
      </FormField>
      <div>
        <Button
          :disabled="busy || !manualTarget || granted.has(manualTarget)"
          @click="change(manualTarget, 'grant')"
          >授予</Button
        >
      </div>
    </div>
    <div class="content-flow-small">
      <Heading :level="2" variant="title" size="small">私聊认领口令</Heading>

      <Descriptions
        v-if="claim"
        :columns="2"
        :items="[
          {
            key: 'status',
            label: '状态',
            value: claimLabels[claim.state] ?? '未知',
          },
          ...(claim.expires_at
            ? [
                {
                  key: 'expiration',
                  label: '到期时间',
                  value: formatDateTime(claim.expires_at * 1000),
                },
              ]
            : []),
          ...(claim.identity
            ? [{ key: 'identity', label: '绑定身份', value: claim.identity }]
            : []),
        ]"
      />
      <div class="content-flow-small">
        <Button variant="outlined" @click="generateClaim">生成口令</Button>
        <Button
          variant="text"
          :disabled="!claim || claim.state !== 'active'"
          @click="revokeClaim"
          >撤销口令</Button
        >
      </div>
      <InlineMessage v-if="claimToken" tone="warning" announcement="polite">
        口令仅显示一次，请在私聊中发送 <code>/claim {{ claimToken }}</code
        >。离开此页后无法再次读取。
      </InlineMessage>
    </div>
    <div>
      <Button variant="text" :disabled="loading" @click="load">重新读取</Button>
    </div>
  </section>
</template>
