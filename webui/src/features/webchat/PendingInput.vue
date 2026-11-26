<script setup lang="ts">
import { ref } from "vue";
import { useChatState, statuses } from "./state";
import { Button } from "@/components/yam3x/button";
import { Descriptions } from "@/components/yam3x/descriptions";
import { Dialog } from "@/components/yam3x/dialog";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ExpandableListItem } from "@/components/yam3x/list";
const chat = useChatState(),
  discard = ref(false);
function abandon() {
  if (chat.abandon()) discard.value = false;
}
</script>
<template>
  <section
    v-if="chat.pending.value || chat.invalid.value || chat.error.value"
    class="content-flow-small"
    aria-label="待核对发送"
  >
    <InlineMessage v-if="chat.error.value" tone="error" announcement="polite">{{
      chat.error.value
    }}</InlineMessage>
    <InlineMessage
      v-if="chat.invalid.value"
      tone="warning"
      announcement="polite"
      >本地待核对记录无法识别，不会自动转换或提交。</InlineMessage
    >
    <template v-if="chat.pending.value">
      <InlineMessage
        tone="warning"
        announcement="polite"
        :title="chat.busy.value ? '正在核对发送' : '发送结果待核对'"
      />
      <div class="filter-row">
        <Button
          variant="text"
          :href="`#/webchat/${encodeURIComponent(chat.pending.value.conversation_id)}`"
          >原对话</Button
        ><Button
          variant="outlined"
          :disabled="chat.busy.value"
          @click="chat.retry()"
          >重试发送</Button
        >
      </div>
      <List
        ><ExpandableListItem
          >待核对的输入<template #items
            ><div role="listitem" class="rule-fields content-flow-small">
              <p class="message-text type-body-medium">
                {{ chat.pending.value.text }}
              </p>
              <Descriptions
                :columns="2"
                :items="[
                  {
                    key: 'conversation',
                    label: '对话',
                    value: chat.pending.value.conversation_id,
                  },
                  {
                    key: 'request',
                    label: '发送编号',
                    value: chat.pending.value.request_id,
                  },
                  {
                    key: 'files',
                    label: '附件',
                    value: chat.pending.value.attachments.join('、') || '无',
                  },
                  {
                    key: 'reply',
                    label: '引用',
                    value: chat.pending.value.reply_to ?? '无',
                  },
                  {
                    key: 'mention',
                    label: '提及机器人',
                    value: chat.pending.value.to_me ? '是' : '否',
                  },
                ]"
              /></div></template></ExpandableListItem
      ></List>
    </template>
    <InlineMessage v-if="chat.pending.value && chat.accepted.value" tone="info"
      >已取得消息 {{ chat.accepted.value.message.id }}：{{
        statuses[chat.accepted.value.status]
      }}。本地恢复记录尚未清除。</InlineMessage
    >
    <div v-if="chat.pending.value || chat.invalid.value">
      <Button variant="text" :disabled="chat.busy.value" @click="discard = true"
        >放弃记录</Button
      >
    </div>
    <Dialog
      v-model:open="discard"
      title="放弃本地待核对记录？"
      description="这只清除当前标签页的恢复记录。原消息或插件效果可能已经存在，不会被撤销；请先核对历史再决定是否新发。"
      ><template #actions
        ><Button variant="text" @click="discard = false">取消</Button
        ><Button variant="text" @click="abandon">放弃记录</Button></template
      ></Dialog
    >
  </section>
</template>
