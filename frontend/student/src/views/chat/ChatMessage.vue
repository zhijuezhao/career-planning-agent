<script setup lang="ts">
/**
 * 聊天消息组件
 * - 用户：纯文本气泡
 * - AI：Markdown 渲染（复用 ReportMarkdown）+ 可视化载荷（ChatViz）
 * - 流式期间用纯文本 + 光标，避免每帧重解析 Markdown
 */
import { computed, ref, watch } from 'vue'
import { UserFilled, Cpu } from '@element-plus/icons-vue'
import ReportMarkdown from '@/components/ReportMarkdown.vue'
import ChatViz from '@/components/ChatViz.vue'
import type { ChatViz as ChatVizType } from '@/api/chat'

interface Props {
  role: 'user' | 'assistant'
  content: string
  streaming?: boolean
  viz?: ChatVizType[] | null
}

const props = withDefaults(defineProps<Props>(), {
  streaming: false,
  viz: null,
})

const displayContent = ref('')

watch(
  () => props.content,
  (newVal) => {
    displayContent.value = newVal
  },
  { immediate: true },
)

const isAssistant = computed(() => props.role === 'assistant')
</script>

<template>
  <div class="chat-message" :class="{ 'is-user': !isAssistant, 'is-assistant': isAssistant }">
    <div class="message-avatar" :class="isAssistant ? 'avatar-ai' : 'avatar-user'">
      <el-icon :size="15">
        <Cpu v-if="isAssistant" />
        <UserFilled v-else />
      </el-icon>
    </div>

    <div class="message-body">
      <div class="message-role-label">{{ isAssistant ? 'AI 职业规划师' : '我' }}</div>

      <div class="message-bubble">
        <template v-if="isAssistant">
          <div v-if="streaming" class="message-text">{{ displayContent }}<span class="typing-cursor" /></div>
          <ReportMarkdown v-else-if="displayContent" :text="displayContent" />
        </template>
        <p v-else class="message-text">{{ displayContent }}</p>
      </div>

      <ChatViz v-for="(item, index) in viz ?? []" :key="index" :viz="item" />
    </div>
  </div>
</template>

<style scoped>
.chat-message {
  display: flex;
  gap: 9px;
  margin-bottom: 14px;
  animation: messageSlideIn 0.28s var(--ease);
}
@keyframes messageSlideIn {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
.is-user {
  flex-direction: row-reverse;
}

.message-avatar {
  flex: none;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #fff;
}
.avatar-ai {
  background: linear-gradient(135deg, var(--acc), var(--acc-fill));
}
.avatar-user {
  background: var(--line);
  color: var(--ink-2);
}

.message-body {
  max-width: 78%;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.is-user .message-body {
  align-items: flex-end;
}
.message-role-label {
  padding: 0 2px;
  font-size: 9.5px;
  color: var(--ink-3);
}

.message-bubble {
  padding: 9px 12px;
  border-radius: 12px;
  font-size: 12px;
  line-height: 1.85;
  word-break: break-word;
}
.is-assistant .message-bubble {
  background: var(--surface);
  border: 1px solid var(--line);
  border-top-left-radius: 4px;
  color: var(--ink-2);
}
.is-user .message-bubble {
  background: var(--acc-soft);
  border: 1px solid rgba(37, 99, 235, 0.2);
  border-top-right-radius: 4px;
  color: var(--ink);
}
.message-text {
  margin: 0;
  white-space: pre-wrap;
}

.typing-cursor {
  display: inline-block;
  width: 2px;
  height: 14px;
  margin-left: 2px;
  background: var(--acc);
  vertical-align: text-bottom;
  animation: blink 0.8s infinite;
}
@keyframes blink {
  0%,
  50% {
    opacity: 1;
  }
  51%,
  100% {
    opacity: 0;
  }
}
</style>
