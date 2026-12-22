<template>
  <div class="w-full" data-testid="stepper">
    <div class="flex items-center justify-between">
      <div
        v-for="(step, index) in steps"
        :key="step.key || index"
        class="flex items-center flex-1"
        :class="index === steps.length - 1 ? 'flex-none' : ''"
      >
        <component
          :is="clickable ? 'button' : 'div'"
          :type="clickable ? 'button' : undefined"
          :role="!clickable && step.subtitle ? 'group' : undefined"
          class="flex items-center gap-1.5 sm:gap-2 text-left"
          :class="clickable ? 'cursor-pointer rounded-md px-1 py-0.5 transition hover:bg-[rgba(7,193,96,0.06)] focus-visible:outline-2 focus-visible:outline-[#07C160]' : ''"
          :data-testid="`stepper-step-${index}`"
          :data-step-status="resolveStatus(step, index)"
          :aria-current="resolveStatus(step, index) === 'active' ? 'step' : undefined"
          :aria-label="step.subtitle ? `${step.title}：${step.subtitle}` : undefined"
          @click="clickable ? emit('select', index) : undefined"
        >
          <!-- 步骤圆点 -->
          <div
            class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-[11px] font-medium transition-colors duration-200"
            :class="getStepClass(step, index)"
            :aria-label="`${index + 1}. ${step.title}`"
            :title="step.description || step.title"
          >
            <!-- 已完成显示勾选 -->
            <svg v-if="resolveStatus(step, index) === 'done'" class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" />
            </svg>
            <!-- 错误显示感叹号 -->
            <span v-else-if="resolveStatus(step, index) === 'error'" class="font-bold">!</span>
            <!-- 警告显示感叹号 -->
            <span v-else-if="resolveStatus(step, index) === 'warning'" class="font-bold">!</span>
            <!-- 进行中/未开始显示数字 -->
            <span v-else>{{ index + 1 }}</span>
          </div>
          <!-- 步骤标题与可选副标题 -->
          <div class="hidden sm:block">
            <div
              class="whitespace-nowrap text-[13px] transition-colors duration-200"
              :class="getTextClass(step, index)"
            >
              {{ step.title }}
            </div>
            <div
              v-if="step.subtitle"
              class="whitespace-nowrap text-[10px] leading-tight text-[#7F8782]"
            >
              {{ step.subtitle }}
            </div>
          </div>
        </component>

        <!-- 连接线 -->
        <div
          v-if="index < steps.length - 1"
          class="mx-1.5 h-px flex-1 transition-colors duration-200 sm:mx-3"
          :class="getConnectorClass(step, index)"
        ></div>
      </div>
    </div>
  </div>
</template>

<script setup>
const props = defineProps({
  steps: {
    type: Array,
    required: true,
    // 每个 step 支持 { key?: string, title: string, subtitle?: string, description?: string, status?: 'pending'|'active'|'done'|'error'|'warning' }
  },
  currentStep: {
    type: Number,
    default: 0,
  },
  clickable: {
    type: Boolean,
    default: false,
  },
})

const emit = defineEmits(['select'])

const VALID_STATUSES = new Set(['pending', 'active', 'done', 'error', 'warning'])

const resolveStatus = (step, index) => {
  const explicit = String(step?.status || '').trim().toLowerCase()
  if (VALID_STATUSES.has(explicit)) return explicit
  if (index < props.currentStep) return 'done'
  if (index === props.currentStep) return 'active'
  return 'pending'
}

// 状态靠「填充 + 字重 + 语义色」区分，不靠把未开始的步骤调淡。
const getStepClass = (step, index) => {
  const status = resolveStatus(step, index)
  if (status === 'done') {
    return 'border border-[rgba(17,24,20,0.14)] bg-[#EAF8EF] text-[#07A34F]'
  }
  if (status === 'error') {
    return 'border border-[#FA5151] bg-[#FFF1F1] text-[#C93A3A]'
  }
  if (status === 'warning') {
    return 'border border-[#E5A93C] bg-[#FFF8E6] text-[#9A6700]'
  }
  if (status === 'active') {
    return 'border border-[#07C160] bg-[#07C160] text-white'
  }
  return 'border border-[rgba(17,24,20,0.14)] text-[#6E756F]'
}

const getTextClass = (step, index) => {
  const status = resolveStatus(step, index)
  if (status === 'error') return 'font-medium text-[#C93A3A]'
  if (status === 'warning') return 'font-medium text-[#9A6700]'
  if (status === 'active' || index === props.currentStep) return 'font-medium text-[#101613]'
  if (status === 'done') return 'font-medium text-[#078A45]'
  return 'text-[#5A625D]'
}

const getConnectorClass = (step, index) => {
  const status = resolveStatus(step, index)
  if (status === 'done') return 'bg-[#9BD9B5]'
  if (status === 'error') return 'bg-[#F5B5B5]'
  return 'bg-[rgba(17,24,20,0.12)]'
}
</script>
