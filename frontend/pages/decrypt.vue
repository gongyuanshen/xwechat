<template>
  <div class="decrypt-page theme-scope theme-page min-h-screen flex items-center justify-center py-8">
    
    <div class="max-w-4xl mx-auto px-6 w-full">
      <!-- 步骤指示器 -->
      <div class="mb-8">
        <button v-if="currentStep === 0" type="button" :disabled="loading || isGettingDbKey"
          class="mb-3 text-sm text-[var(--app-text-secondary)] underline disabled:opacity-50"
          @click="navigateTo('/connection')">检查连接与数据状态</button>
        <Stepper :steps="steps" :current-step="currentStep" />
      </div>

      <!-- 步骤1: 数据库解密 -->
      <div v-if="currentStep === 0" class="bg-white rounded-2xl border border-[#EDEDED]">
        <div class="p-8">
          <div class="flex items-center mb-6">
            <div class="w-12 h-12 bg-[#07C160] rounded-lg flex items-center justify-center mr-4">
              <svg class="w-7 h-7 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"/>
              </svg>
            </div>
            <div>
              <h2 class="text-xl font-bold text-[#000000e6]">数据库解密</h2>
              <p class="text-sm text-[#7F7F7F]">输入密钥和路径开始解密</p>
            </div>
          </div>
          
          <form @submit.prevent="handleDecrypt" class="space-y-6">
            <!-- 密钥输入 -->
            <div>
              <div class="text-sm font-medium text-[#000000e6] mb-2">
                解密密钥 <span class="text-red-500">*</span>
              </div>

              <div class="flex flex-wrap gap-3">
                <button
                    type="button"
                    @click="handleGetDbKey"
                    :disabled="isGettingDbKey || !platformCapabilitiesLoaded"
                    :aria-busy="isGettingDbKey || !platformCapabilitiesLoaded"
                    class="flex-none inline-flex items-center px-4 py-3 bg-[#07C160] text-white rounded-lg text-sm font-medium hover:bg-[#06AD56] transition-all duration-200 disabled:opacity-50 disabled:cursor-wait whitespace-nowrap"
                >
                  <svg v-if="isGettingDbKey || !platformCapabilitiesLoaded" class="animate-spin -ml-1 mr-2 h-4 w-4 text-white" fill="none" viewBox="0 0 24 24">
                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path>
                  </svg>
                  <svg v-else class="w-4 h-4 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                  </svg>
                  {{ !platformCapabilitiesLoaded ? '正在检测系统' : (isGettingDbKey ? '获取中...' : '一键获取数据库密钥') }}
                </button>
                <button
                    v-if="isGettingDbKey"
                    type="button"
                    @click="cancelDbKeyAcquisition"
                    class="flex-none inline-flex items-center px-4 py-3 border border-[#FA5151]/40 text-[#C93A3A] rounded-lg text-sm font-medium hover:bg-[#FFF1F1] transition-colors whitespace-nowrap"
                >
                  停止并恢复
                </button>
              </div>
              <details ref="manualDbKey" class="mt-3 text-sm">
                <summary class="cursor-pointer text-[var(--app-text-primary)]">
                  手动填写解密密钥<span v-if="formData.key">（已填写 {{ formData.key.length }}/64 位）</span>
                </summary>
                <input
                  id="key" v-model="formData.key" type="password" required autocomplete="off" spellcheck="false"
                  aria-label="解密密钥" placeholder="请输入64位十六进制密钥"
                  class="mt-2 w-full px-4 py-3 bg-white border border-[#EDEDED] rounded-lg font-mono text-sm focus:outline-none focus:ring-2 focus:ring-[#07C160]"
                  :class="{ 'border-red-500': formErrors.key }"
                  @invalid="manualDbKey.open = true"
                />
              </details>
              <p v-if="formErrors.key" role="alert" class="mt-1 text-sm text-red-600 flex items-center">
                <svg class="w-4 h-4 mr-1" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>
                </svg>
                {{ formErrors.key }}
              </p>
              <p class="mt-2 text-xs text-[#7F7F7F] flex items-center">
                <svg class="w-4 h-4 mr-1 text-[#10AEEF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>
                </svg>
                <span>离线模式：请先填写当前账号的 db_storage 绝对路径，再从已登录微信的内存中扫描并验证数据库密钥。您也可以手动输入已知的64位密钥。</span>
              </p>
            </div>
            
            <!-- 数据库路径输入 -->
            <div>
              <label for="dbPath" class="block text-sm font-medium text-[#000000e6] mb-2">
                <svg class="w-4 h-4 inline mr-1" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 7v10a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-6l-2-2H5a2 2 0 00-2 2z"/>
                </svg>
                数据库存储路径 <span class="text-red-500">*</span>
              </label>
              <input
                id="dbPath"
                v-model="formData.db_storage_path"
                type="text"
                placeholder="例如: D:\wechatMSG\xwechat_files\wxid_xxx\db_storage"
                class="w-full px-4 py-3 bg-white border border-[#EDEDED] rounded-lg font-mono text-sm focus:outline-none focus:ring-2 focus:ring-[#07C160] focus:border-transparent transition-all duration-200"
                :class="{ 'border-red-500': formErrors.db_storage_path, 'privacy-blur': privacy.privacyMode }"
                required
              />
              <p v-if="formErrors.db_storage_path" class="mt-1 text-sm text-red-600 flex items-center" role="alert">
                <svg class="w-4 h-4 mr-1" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>
                </svg>
                {{ formErrors.db_storage_path }}
              </p>
              <p class="mt-2 text-xs text-[#7F7F7F] flex items-center">
                <svg class="w-4 h-4 mr-1 text-[#10AEEF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>
                </svg>
                请输入数据库文件所在的绝对路径
              </p>

            </div>
            
            <!-- 提交按钮 -->
            <div class="pt-4 border-t border-[#EDEDED]">
              <div class="flex flex-wrap items-center justify-center gap-3">
                <button
                  type="button"
                  data-testid="decrypt-step-back"
                  @click="goBackFromCurrentStep"
                  class="inline-flex items-center px-6 py-3 bg-white text-[#000000e6] border border-[#EDEDED] rounded-lg text-base font-medium hover:bg-gray-50 transition-all duration-200"
                >
                  <svg class="w-5 h-5 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7"/>
                  </svg>
                  返回账号选择
                </button>
                <button
                  type="submit"
                  :disabled="loading"
                  class="inline-flex items-center px-8 py-3 bg-[#07C160] text-white rounded-lg text-base font-medium hover:bg-[#06AD56] transform hover:scale-105 transition-all duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <svg v-if="!loading" class="w-5 h-5 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 11V7a4 4 0 118 0m-4 8v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2z"/>
                  </svg>
                  <svg v-if="loading" class="w-5 h-5 mr-2 animate-spin" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                  </svg>
                  {{ loading ? '解密中...' : '开始解密' }}
                </button>
              </div>
            </div>

            <!-- 解密进度 -->
            <div v-if="loading || dbDecryptProgress.total > 0" class="mt-6">
              <div class="flex items-center justify-between mb-2">
                <div class="text-sm text-[#7F7F7F]">
                  {{ dbDecryptProgress.message || (loading ? '解密中...' : '') }}
                </div>
                <div v-if="dbDecryptProgress.total > 0" class="text-sm font-mono text-[#000000e6]">
                  {{ dbDecryptProgress.current }} / {{ dbDecryptProgress.total }}
                </div>
              </div>

              <div class="w-full bg-gray-200 rounded-full h-2 overflow-hidden">
                <div
                  class="h-full bg-[#07C160] transition-all duration-300"
                  :style="{ width: dbProgressPercent + '%' }"
                ></div>
              </div>

              <div v-if="dbDecryptProgress.current_file" class="mt-2 text-xs text-[#7F7F7F] truncate font-mono">
                {{ dbDecryptProgress.current_file }}
              </div>

              <div v-if="dbDecryptProgress.total > 0" class="mt-3 grid grid-cols-2 gap-4 text-center">
                <div class="bg-gray-50 rounded-lg p-3">
                  <div class="text-lg font-bold text-[#07C160]">{{ dbDecryptProgress.success_count }}</div>
                  <div class="text-xs text-[#7F7F7F]">成功</div>
                </div>
                <div class="bg-gray-50 rounded-lg p-3">
                  <div class="text-lg font-bold text-[#FA5151]">{{ dbDecryptProgress.fail_count }}</div>
                  <div class="text-xs text-[#7F7F7F]">失败</div>
                </div>
              </div>
            </div>
          </form>
        </div>
      </div>

      <!-- 步骤2: 填写图片密钥 -->
      <div v-if="currentStep === 1" class="bg-white rounded-2xl border border-[#EDEDED]">
        <div class="p-8">
          <div class="flex items-center mb-6">
            <div class="w-12 h-12 bg-[#10AEEF] rounded-lg flex items-center justify-center mr-4">
              <svg class="w-7 h-7 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z"/>
              </svg>
            </div>
            <div>
              <h2 class="text-xl font-bold text-[#000000e6]">图片密钥</h2>
              <p class="text-sm text-[#7F7F7F]">填写后会自动保存并下次回填</p>
            </div>
          </div>

          <!-- 填写密钥 -->
          <div class="mb-6">
            <div class="bg-gray-50 rounded-lg p-4">

              <div class="flex flex-col gap-3 mb-3 pb-3 border-b border-gray-200 sm:flex-row sm:items-center sm:justify-between">
                <span class="text-sm font-medium text-gray-500">此步骤将为您解密微信聊天中的图片</span>
                <button
                  type="button"
                  @click="scanImageKeyMemory"
                  :disabled="isImageKeyAcquisitionPending || !imageKeyMemoryScanSupported"
                  :aria-busy="isScanningImageKeyMemory"
                  :title="imageKeyMemoryScanSupported ? '扫描微信内存获取图片密钥' : imageKeyMemoryScanNote"
                  class="inline-flex h-9 shrink-0 items-center justify-center self-start rounded-lg border border-[#10AEEF] px-3 text-sm font-medium text-[#087FAE] transition-colors hover:bg-[#EAF8FE] disabled:cursor-not-allowed disabled:opacity-60 sm:self-auto"
                >
                  <svg v-if="isScanningImageKeyMemory" class="mr-2 h-4 w-4 animate-spin" fill="none" viewBox="0 0 24 24" aria-hidden="true">
                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v4a4 4 0 00-4 4H4z"></path>
                  </svg>
                  <svg v-else class="mr-2 h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                    <rect x="5" y="5" width="14" height="14" rx="2" stroke-width="2"></rect>
                    <path stroke-linecap="round" stroke-width="2" d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3"></path>
                  </svg>
                  {{ imageKeyMemoryScanChecking ? '正在检测扫描资源' : (!imageKeyMemoryScanSupported ? '扫描资源不可用' : (isScanningImageKeyMemory ? '正在扫描...' : '扫描微信内存')) }}
                </button>
              </div>
              <p
                v-if="!imageKeyMemoryScanSupported"
                data-testid="image-key-memory-scan-unavailable"
                role="alert"
                class="mb-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800"
              >
                {{ imageKeyMemoryScanNote }}
                <button v-if="platformCapabilitiesError" type="button" class="ml-2 underline"
                  :disabled="!platformCapabilitiesLoaded" @click="loadPlatformCapabilities">重新检测扫描资源</button>
              </p>
              <div class="min-h-6" aria-live="polite">
                <p
                  v-if="imageMemoryScanMessage"
                  role="status"
                  class="mb-3 text-xs"
                  :class="imageMemoryScanState === 'success' ? 'text-[#078A45]' : imageMemoryScanState === 'error' ? 'text-[#C83C3C]' : 'text-[#087FAE]'"
                >
                  {{ imageMemoryScanMessage }}
                </p>
              </div>
              <p class="mt-3 mb-4 text-xs text-[#7F7F7F] flex items-center">
                <svg class="w-4 h-4 mr-1 text-[#10AEEF]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>
                </svg>
                系统已尝试通过本地算法获取并验证图片密钥。如果输入框为空，请使用内存扫描或手动填写。
              </p>

              <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label class="block text-sm font-medium text-[#000000e6] mb-2">XOR（必填）</label>
                  <input
                      v-model="manualKeys.xor_key"
                      @input="markImageKeysManual"
                      type="text"
                      placeholder="例如：0xA5"
                      class="w-full px-4 py-2 border border-[#EDEDED] rounded-lg focus:ring-2 focus:ring-[#10AEEF] focus:border-transparent font-mono"
                  />
                  <p v-if="manualKeyErrors.xor_key" class="text-xs text-red-500 mt-1">{{ manualKeyErrors.xor_key }}</p>
                </div>
                <div>
                  <label class="block text-sm font-medium text-[#000000e6] mb-2">AES（可选）</label>
                  <input
                      v-model="manualKeys.aes_key"
                      @input="markImageKeysManual"
                      type="text"
                      placeholder="16 个字符（V4-V2 需要）"
                      class="w-full px-4 py-2 border border-[#EDEDED] rounded-lg focus:ring-2 focus:ring-[#10AEEF] focus:border-transparent font-mono"
                  />
                  <p v-if="manualKeyErrors.aes_key" class="text-xs text-red-500 mt-1">{{ manualKeyErrors.aes_key }}</p>
                </div>
              </div>
            </div>
          </div>

          <!-- 操作按钮 -->
          <div class="flex flex-wrap items-center gap-3 pt-5 border-t border-[#EDEDED]">
            <button
              type="button"
              data-testid="decrypt-step-back"
              @click="goBackFromCurrentStep"
              class="inline-flex items-center px-4 py-2.5 text-[#5B6B60] rounded-lg font-medium hover:bg-[#F0F5F1] hover:text-[#07C160] transition-colors duration-200"
            >
              <svg class="w-4 h-4 mr-1.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7"/>
              </svg>
              上一步
            </button>

            <div class="flex-1"></div>

            <button
              type="button"
              @click="skipToChat"
              :disabled="isImageKeyAcquisitionPending"
              class="inline-flex items-center px-4 py-2.5 text-[#7F7F7F] rounded-lg font-medium hover:bg-[#F0F5F1] hover:text-[#07C160] transition-colors duration-200 disabled:cursor-not-allowed disabled:opacity-60"
            >
              跳过，直接查看聊天记录
            </button>

            <button
              type="button"
              @click="goToMediaDecryptStep"
              :disabled="isImageKeyAcquisitionPending"
              class="inline-flex items-center px-6 py-2.5 bg-[#07C160] text-white rounded-lg font-medium shadow-sm shadow-[#07C160]/20 hover:bg-[#06AD56] transition-all duration-200 disabled:cursor-not-allowed disabled:opacity-60"
            >
              下一步
              <svg class="w-4 h-4 ml-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7"/>
              </svg>
            </button>
          </div>
        </div>
      </div>

      <!-- 步骤3: 图片解密 -->
      <div v-if="currentStep === 2" class="bg-white rounded-2xl border border-[#EDEDED]">
        <div class="p-8">
          <div class="flex items-center justify-between mb-6">
            <div class="flex items-center">
              <div class="w-12 h-12 bg-[#07C160] rounded-lg flex items-center justify-center mr-4">
                <svg class="w-7 h-7 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z"/>
                </svg>
              </div>
              <div>
                <div class="flex items-center gap-2">
                  <h2 class="text-xl font-bold text-[#000000e6]">批量解密图片</h2>
                  <span class="inline-flex items-center rounded-full bg-[#EAF4EE] px-2 py-0.5 text-xs font-medium text-[#07C160]">可选</span>
                  <span class="relative inline-flex group">
                    <button type="button" aria-label="为什么图片解密与表情下载是可选的" class="flex h-[18px] w-[18px] items-center justify-center rounded-full border border-[#C9E2D3] text-[11px] font-bold leading-none text-[#7F9585] transition-colors hover:border-[#07C160] hover:text-[#07C160] focus:outline-none">?</button>
                    <span role="tooltip" class="pointer-events-none absolute left-0 top-full z-30 mt-2 w-72 rounded-lg bg-[#1F2A24] px-3 py-2 text-xs leading-relaxed text-white opacity-0 shadow-lg transition-opacity duration-150 group-hover:opacity-100">
                      「图片解密」和「表情下载」为可选步骤，适用于一次性迁移数据、加快聊天图片加载与后续导出的加速。仅需查看聊天记录可直接跳过。
                    </span>
                  </span>
                </div>
                <p class="mt-1 text-sm text-[#7F7F7F]">解密加密图片文件(.dat)，加速迁移与后续导出；不需要可直接查看聊天记录</p>
              </div>
            </div>
            <!-- 进度计数 -->
            <div v-if="mediaDecrypting && decryptProgress.total > 0" class="text-right">
              <div class="text-lg font-bold text-[#07C160]">{{ decryptProgress.current }} / {{ decryptProgress.total }}</div>
              <div class="text-xs text-[#7F7F7F]">已处理 / 总图片</div>
            </div>
          </div>

          <div class="mb-6 flex items-center justify-between gap-4 rounded-xl border border-[#DCEBE2] bg-[#F4FAF6] px-5 py-4">
            <div class="min-w-0">
              <div class="flex items-center gap-2 text-sm font-medium text-[#000000e6]">
                <svg class="w-4 h-4 text-[#07C160]" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/>
                </svg>
                解密并发线程数
              </div>
              <p class="mt-1 text-xs text-[#7F7F7F]">默认 10；图片解密主要吃本地磁盘和 CPU，机器较快可适度调高。</p>
            </div>
            <div class="flex flex-shrink-0 items-center overflow-hidden rounded-lg border border-[#C9E2D3] bg-white">
              <button type="button" aria-label="减少线程数" @click="mediaDecryptConcurrency = Math.max(1, (Number(mediaDecryptConcurrency) || 10) - 1)" :disabled="mediaDecrypting" class="flex h-9 w-9 items-center justify-center text-lg leading-none text-[#07C160] transition-colors hover:bg-[#EAF4EE] disabled:opacity-40 disabled:hover:bg-transparent">−</button>
              <input
                v-model.number="mediaDecryptConcurrency"
                type="number"
                min="1"
                max="64"
                step="1"
                :disabled="mediaDecrypting"
                class="spin-none h-9 w-14 border-x border-[#C9E2D3] text-center text-sm font-semibold text-[#000000e6] focus:bg-[#F4FAF6] focus:outline-none disabled:bg-gray-50"
              />
              <button type="button" aria-label="增加线程数" @click="mediaDecryptConcurrency = Math.min(64, (Number(mediaDecryptConcurrency) || 10) + 1)" :disabled="mediaDecrypting" class="flex h-9 w-9 items-center justify-center text-lg leading-none text-[#07C160] transition-colors hover:bg-[#EAF4EE] disabled:opacity-40 disabled:hover:bg-transparent">+</button>
            </div>
          </div>

          <!-- 实时进度条 -->
          <div v-if="mediaDecrypting || decryptProgress.total > 0" class="mb-6">
            <!-- 进度条 -->
            <div class="mb-3">
              <div class="flex justify-between text-xs text-[#7F7F7F] mb-1">
                <span>{{ decryptProgress.message || '解密进度' }}</span>
                <span>{{ progressPercent }}%</span>
              </div>
              <div class="w-full bg-gray-200 rounded-full h-2.5 overflow-hidden">
                <div 
                  class="h-2.5 rounded-full transition-all duration-300 ease-out"
                  :class="decryptProgress.status === 'complete' ? 'bg-[#07C160]' : decryptProgress.status === 'cancelled' ? 'bg-[#FAAD14]' : 'bg-[#07C160]'"
                  :style="{ width: progressPercent + '%' }"
                ></div>
              </div>
            </div>

            <!-- 当前文件名 -->
            <div v-if="decryptProgress.current_file" class="flex items-center text-sm text-[#7F7F7F] mb-3">
              <svg class="w-4 h-4 mr-2 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14"/>
              </svg>
              <span class="truncate font-mono text-xs">{{ decryptProgress.current_file }}</span>
              <span 
                class="ml-2 px-2 py-0.5 rounded text-xs"
                :class="{
                  'bg-green-100 text-green-700': decryptProgress.fileStatus === 'success',
                  'bg-gray-100 text-gray-600': decryptProgress.fileStatus === 'skip',
                  'bg-red-100 text-red-700': decryptProgress.fileStatus === 'fail'
                }"
              >
                {{ decryptProgress.fileStatus === 'success' ? '解密成功' : decryptProgress.fileStatus === 'skip' ? '已存在' : decryptProgress.fileStatus === 'fail' ? '失败' : '' }}
              </span>
            </div>

            <!-- 实时统计 -->
            <div class="grid grid-cols-5 gap-3 text-center bg-gray-50 rounded-lg p-3">
              <div>
                <div class="text-xl font-bold text-[#10AEEF]">{{ decryptProgress.total }}</div>
                <div class="text-xs text-[#7F7F7F]">总图片</div>
              </div>
              <div>
                <div class="text-xl font-bold text-[#07C160]">{{ decryptProgress.concurrency || getMediaDecryptConcurrency() }}</div>
                <div class="text-xs text-[#7F7F7F]">并发线程</div>
              </div>
              <div>
                <div class="text-xl font-bold text-[#07C160]">{{ decryptProgress.success_count }}</div>
                <div class="text-xs text-[#7F7F7F]">成功</div>
              </div>
              <div>
                <div class="text-xl font-bold text-[#7F7F7F]">{{ decryptProgress.skip_count }}</div>
                <div class="text-xs text-[#7F7F7F]">跳过(已解密)</div>
              </div>
              <div>
                <div class="text-xl font-bold text-[#FA5151]">{{ decryptProgress.fail_count }}</div>
                <div class="text-xs text-[#7F7F7F]">失败</div>
              </div>
            </div>
          </div>

          <!-- 完成后的结果 -->
          <div v-if="mediaDecryptResult && !mediaDecrypting" class="mb-6">
            <div class="bg-green-50 border border-green-200 rounded-lg p-4">
              <div class="flex items-center mb-2">
                <svg class="w-5 h-5 text-green-600 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/>
                </svg>
                <span class="font-medium text-green-700">解密完成</span>
              </div>
              <div class="text-sm text-green-600">
                输出目录: <code class="bg-white px-2 py-1 rounded text-xs">{{ mediaDecryptResult.output_dir }}</code>
              </div>
              <div class="mt-2 grid grid-cols-2 md:grid-cols-4 gap-2 text-xs text-green-700">
                <div>并发线程: {{ mediaDecryptResult.concurrency || decryptProgress.concurrency }}</div>
                <div>平均解密: {{ mediaDecryptResult.decrypt_stats?.avg_decrypt_ms || 0 }} ms</div>
                <div>最大解密: {{ mediaDecryptResult.decrypt_stats?.max_decrypt_ms || 0 }} ms</div>
                <div>慢解密数: {{ mediaDecryptResult.decrypt_stats?.slow_decrypt_count || 0 }}</div>
              </div>
            </div>
          </div>

          <!-- 失败原因说明 -->
          <div v-if="decryptProgress.fail_count > 0" class="mb-6">
            <details class="text-sm">
              <summary class="cursor-pointer text-[#7F7F7F] hover:text-[#000000e6]">
                <span class="ml-1">查看失败原因说明</span>
              </summary>
              <div class="mt-2 bg-gray-50 rounded-lg p-3 text-xs text-[#7F7F7F]">
                <p class="mb-2">可能的失败原因：</p>
                <ul class="list-disc list-inside space-y-1">
                  <li><strong>解密后非有效图片</strong>：文件不是图片格式(如视频缩略图损坏)</li>
                  <li><strong>V4-V2版本需要AES密钥</strong>：请返回图片密钥步骤，通过内存扫描或手动填写 AES 密钥后重试解密</li>
                  <li><strong>未知加密版本</strong>：新版微信使用了不支持的加密方式</li>
                  <li><strong>文件为空</strong>：原始文件损坏或为空文件</li>
                </ul>
              </div>
            </details>
          </div>

          <!-- 操作按钮 -->
          <div class="flex flex-wrap items-center gap-3 pt-5 border-t border-[#EDEDED]">
            <button
              type="button"
              data-testid="decrypt-step-back"
              @click="goBackFromCurrentStep"
              class="inline-flex items-center px-4 py-2.5 text-[#5B6B60] rounded-lg font-medium hover:bg-[#F0F5F1] hover:text-[#07C160] transition-colors duration-200"
            >
              <svg class="w-4 h-4 mr-1.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7"/>
              </svg>
              上一步
            </button>

            <div class="flex-1"></div>

            <button
              type="button"
              @click="decryptAllImages"
              :disabled="mediaDecrypting"
              class="inline-flex items-center px-5 py-2.5 border border-[#C9E2D3] bg-transparent text-[#07C160] rounded-lg font-medium hover:bg-[#EAF4EE] transition-all duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <svg v-if="mediaDecrypting" class="w-4 h-4 mr-2 animate-spin" fill="none" viewBox="0 0 24 24">
                <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path>
              </svg>
              <svg v-else class="w-4 h-4 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14"/>
              </svg>
              {{ mediaDecrypting ? '解密中...' : (mediaDecryptResult ? '重新解密' : '开始解密图片') }}
            </button>
            <button
              v-if="mediaDecrypting"
              @click="cancelMediaDecrypt"
              class="inline-flex items-center px-5 py-2.5 bg-[#FA5151] text-white rounded-lg font-medium hover:bg-[#E54D4D] transition-all duration-200"
            >
              停止解密
            </button>
            <button
              @click="goToEmojiDownloadStep"
              :disabled="mediaDecrypting"
              class="inline-flex items-center px-5 py-2.5 border border-[#C9E2D3] bg-transparent text-[#07C160] rounded-lg font-medium hover:bg-[#EAF4EE] transition-all duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              下一步：下载表情
              <svg class="w-4 h-4 ml-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7"/>
              </svg>
            </button>
            <button
              @click="skipToChat"
              :disabled="mediaDecrypting"
              class="inline-flex items-center px-6 py-2.5 bg-[#07C160] text-white rounded-lg font-medium shadow-sm shadow-[#07C160]/20 hover:bg-[#06AD56] transition-all duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              查看聊天记录
              <svg class="w-4 h-4 ml-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7"/>
              </svg>
            </button>
          </div>
        </div>
      </div>

      <!-- 步骤4: 表情下载 -->
      <div v-if="currentStep === 3" class="bg-white rounded-2xl border border-[#EDEDED]">
        <div class="p-8">
          <div class="flex items-center justify-between mb-6">
            <div class="flex items-center">
              <div class="w-12 h-12 bg-[#07C160] rounded-lg flex items-center justify-center mr-4">
                <svg class="w-7 h-7 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.828 14.828a4 4 0 01-5.656 0M9 10h.01M15 10h.01M12 21a9 9 0 100-18 9 9 0 000 18z"/>
                </svg>
              </div>
              <div>
                <div class="flex items-center gap-2">
                  <h2 class="text-xl font-bold text-[#000000e6]">批量下载表情包</h2>
                  <span class="inline-flex items-center rounded-full bg-[#EAF4EE] px-2 py-0.5 text-xs font-medium text-[#07C160]">可选</span>
                  <span class="relative inline-flex group">
                    <button type="button" aria-label="为什么表情下载是可选的" class="flex h-[18px] w-[18px] items-center justify-center rounded-full border border-[#C9E2D3] text-[11px] font-bold leading-none text-[#7F9585] transition-colors hover:border-[#07C160] hover:text-[#07C160] focus:outline-none">?</button>
                    <span role="tooltip" class="pointer-events-none absolute left-0 top-full z-30 mt-2 w-72 rounded-lg bg-[#1F2A24] px-3 py-2 text-xs leading-relaxed text-white opacity-0 shadow-lg transition-opacity duration-150 group-hover:opacity-100">
                      「图片解密」和「表情下载」为可选步骤，适用于一次性迁移数据、加快聊天图片加载与后续导出的加速。仅需查看聊天记录可直接跳过。
                    </span>
                  </span>
                </div>
                <p class="mt-1 text-sm text-[#7F7F7F]">从 emoticon.db 与聊天 XML 收集可下载表情；已下载会自动跳过，不需要可直接跳过</p>
              </div>
            </div>
            <div v-if="emojiDownloading && emojiDownloadProgress.total > 0" class="text-right">
              <div class="text-lg font-bold text-[#07C160]">{{ emojiDownloadProgress.current }} / {{ emojiDownloadProgress.total }}</div>
              <div class="text-xs text-[#7F7F7F]">已处理 / 总表情</div>
            </div>
          </div>

          <p class="mb-4 text-xs text-[#7F7F7F]">
            表情会缓存到本地 `resource` 目录，后续聊天导出时可直接复用，不必再临时查找或下载。
          </p>

          <div class="mb-4 flex items-center justify-between gap-4 rounded-xl border border-[#DCEBE2] bg-[#F4FAF6] px-5 py-4">
            <div class="min-w-0">
              <div class="flex items-center gap-2 text-sm font-medium text-[#000000e6]">
                <svg class="w-4 h-4 text-[#07C160]" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/>
                </svg>
                下载并发线程数
              </div>
              <p class="mt-1 text-xs text-[#7F7F7F]">默认 20；网络带宽足够可调高，超时/失败变多时建议调低。</p>
            </div>
            <div class="flex flex-shrink-0 items-center overflow-hidden rounded-lg border border-[#C9E2D3] bg-white">
              <button type="button" aria-label="减少线程数" @click="emojiDownloadConcurrency = Math.max(1, (Number(emojiDownloadConcurrency) || 20) - 1)" :disabled="emojiDownloading" class="flex h-9 w-9 items-center justify-center text-lg leading-none text-[#07C160] transition-colors hover:bg-[#EAF4EE] disabled:opacity-40 disabled:hover:bg-transparent">−</button>
              <input
                v-model.number="emojiDownloadConcurrency"
                type="number"
                min="1"
                max="100"
                step="1"
                :disabled="emojiDownloading"
                class="spin-none h-9 w-14 border-x border-[#C9E2D3] text-center text-sm font-semibold text-[#000000e6] focus:bg-[#F4FAF6] focus:outline-none disabled:bg-gray-50"
              />
              <button type="button" aria-label="增加线程数" @click="emojiDownloadConcurrency = Math.min(100, (Number(emojiDownloadConcurrency) || 20) + 1)" :disabled="emojiDownloading" class="flex h-9 w-9 items-center justify-center text-lg leading-none text-[#07C160] transition-colors hover:bg-[#EAF4EE] disabled:opacity-40 disabled:hover:bg-transparent">+</button>
            </div>
          </div>

          <div v-if="emojiDownloading || emojiDownloadProgress.total > 0" class="mb-4">
            <div class="mb-3">
              <div class="flex justify-between text-xs text-[#7F7F7F] mb-1">
                <span>{{ emojiDownloadProgress.message || '下载进度' }}</span>
                <span>{{ emojiProgressPercent }}%</span>
              </div>
              <div class="w-full bg-gray-200 rounded-full h-2.5 overflow-hidden">
                <div
                  class="h-2.5 rounded-full transition-all duration-300 ease-out"
                  :class="emojiDownloadProgress.status === 'complete' ? 'bg-[#07C160]' : emojiDownloadProgress.status === 'cancelled' ? 'bg-[#FAAD14]' : 'bg-[#07C160]'"
                  :style="{ width: emojiProgressPercent + '%' }"
                ></div>
              </div>
            </div>

            <div v-if="emojiDownloadProgress.current_file" class="flex items-center text-sm text-[#7F7F7F] mb-3">
              <svg class="w-4 h-4 mr-2 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.828 14.828a4 4 0 01-5.656 0M9 10h.01M15 10h.01M12 21a9 9 0 100-18 9 9 0 000 18z"/>
              </svg>
              <span class="truncate font-mono text-xs">{{ emojiDownloadProgress.current_file }}</span>
              <span
                class="ml-2 px-2 py-0.5 rounded text-xs"
                :class="{
                  'bg-green-100 text-green-700': emojiDownloadProgress.fileStatus === 'success',
                  'bg-gray-100 text-gray-600': emojiDownloadProgress.fileStatus === 'skip',
                  'bg-red-100 text-red-700': emojiDownloadProgress.fileStatus === 'fail'
                }"
              >
                {{ emojiDownloadProgress.fileStatus === 'success' ? '下载成功' : emojiDownloadProgress.fileStatus === 'skip' ? '已存在' : emojiDownloadProgress.fileStatus === 'fail' ? '失败' : '' }}
              </span>
            </div>

            <div class="grid grid-cols-5 gap-3 text-center bg-gray-50 rounded-lg p-3">
              <div>
                <div class="text-xl font-bold text-[#10AEEF]">{{ emojiDownloadProgress.total }}</div>
                <div class="text-xs text-[#7F7F7F]">总表情</div>
              </div>
              <div>
                <div class="text-xl font-bold text-[#07C160]">{{ emojiDownloadProgress.concurrency || getEmojiDownloadConcurrency() }}</div>
                <div class="text-xs text-[#7F7F7F]">并发线程</div>
              </div>
              <div>
                <div class="text-xl font-bold text-[#07C160]">{{ emojiDownloadProgress.success_count }}</div>
                <div class="text-xs text-[#7F7F7F]">成功</div>
              </div>
              <div>
                <div class="text-xl font-bold text-[#7F7F7F]">{{ emojiDownloadProgress.skip_count }}</div>
                <div class="text-xs text-[#7F7F7F]">跳过(已下载)</div>
              </div>
              <div>
                <div class="text-xl font-bold text-[#FA5151]">{{ emojiDownloadProgress.fail_count }}</div>
                <div class="text-xs text-[#7F7F7F]">失败</div>
              </div>
            </div>
          </div>

          <div v-if="emojiDownloadResult && !emojiDownloading" class="mb-4">
            <div class="bg-green-50 border border-green-200 rounded-lg p-4">
              <div class="flex items-center mb-2">
                <svg class="w-5 h-5 text-green-600 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/>
                </svg>
                <span class="font-medium text-green-700">表情下载完成</span>
              </div>
              <div class="text-sm text-green-600">
                输出目录: <code class="bg-white px-2 py-1 rounded text-xs">{{ emojiDownloadResult.output_dir }}</code>
              </div>
              <div class="mt-2 grid grid-cols-2 md:grid-cols-4 gap-2 text-xs text-green-700">
                <div>并发线程: {{ emojiDownloadResult.concurrency || emojiDownloadProgress.concurrency }}</div>
                <div>平均下载: {{ emojiDownloadResult.download_stats?.avg_fetch_ms || 0 }} ms</div>
                <div>最大下载: {{ emojiDownloadResult.download_stats?.max_fetch_ms || 0 }} ms</div>
                <div>慢下载数: {{ emojiDownloadResult.download_stats?.slow_fetch_count || 0 }}</div>
              </div>
            </div>
          </div>

          <div v-if="emojiDownloadProgress.fail_count > 0" class="mb-4">
            <details class="text-sm">
              <summary class="cursor-pointer text-[#7F7F7F] hover:text-[#000000e6]">
                <span class="ml-1">查看表情下载失败说明</span>
              </summary>
              <div class="mt-2 bg-gray-50 rounded-lg p-3 text-xs text-[#7F7F7F]">
                <ul class="list-disc list-inside space-y-1">
                  <li><strong>未找到可下载地址</strong>：该表情在数据库里没有可用的 CDN 链接</li>
                  <li><strong>下载失败</strong>：网络超时、远端资源失效或微信 CDN 已回收文件</li>
                  <li><strong>写入失败</strong>：本地目录无权限或目标文件被占用</li>
                </ul>
              </div>
            </details>
          </div>

          <div class="flex flex-wrap items-center gap-3 pt-5 border-t border-[#EDEDED]">
            <button
              type="button"
              data-testid="decrypt-step-back"
              @click="goBackFromCurrentStep"
              class="inline-flex items-center px-4 py-2.5 text-[#5B6B60] rounded-lg font-medium hover:bg-[#F0F5F1] hover:text-[#07C160] transition-colors duration-200"
            >
              <svg class="w-4 h-4 mr-1.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7"/>
              </svg>
              上一步
            </button>

            <div class="flex-1"></div>

            <button
              @click="downloadAllEmojis"
              :disabled="emojiDownloading"
              class="inline-flex items-center px-5 py-2.5 border border-[#C9E2D3] bg-transparent text-[#07C160] rounded-lg font-medium hover:bg-[#EAF4EE] transition-all duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <svg v-if="emojiDownloading" class="w-4 h-4 mr-2 animate-spin" fill="none" viewBox="0 0 24 24">
                <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path>
              </svg>
              <svg v-else class="w-4 h-4 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.828 14.828a4 4 0 01-5.656 0M9 10h.01M15 10h.01M12 21a9 9 0 100-18 9 9 0 000 18z"/>
              </svg>
              {{ emojiDownloading ? '下载中...' : (emojiDownloadResult ? '重新检查表情' : '开始下载表情') }}
            </button>
            <button
              v-if="emojiDownloading"
              @click="cancelEmojiDownload"
              class="inline-flex items-center px-5 py-2.5 bg-[#FA5151] text-white rounded-lg font-medium hover:bg-[#E54D4D] transition-all duration-200"
            >
              停止下载
            </button>
            <button
              @click="skipToChat"
              :disabled="emojiDownloading"
              class="inline-flex items-center px-4 py-2.5 text-[#7F7F7F] rounded-lg font-medium hover:bg-[#F0F5F1] hover:text-[#07C160] transition-colors duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              跳过语音转文字
            </button>
            <button
              @click="goToVoiceTranscriptionStep"
              :disabled="emojiDownloading"
              class="inline-flex items-center px-6 py-2.5 bg-[#07C160] text-white rounded-lg font-medium shadow-sm shadow-[#07C160]/20 hover:bg-[#06AD56] transition-all duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              下一步：语音转文字
              <svg class="w-4 h-4 ml-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7"/>
              </svg>
            </button>
          </div>
        </div>
      </div>

      <!-- 步骤5: 可选的语音转文字 -->
      <div v-if="currentStep === 4" class="bg-white rounded-2xl border border-[#EDEDED]">
        <div class="p-8">
          <div class="flex items-center mb-6">
            <div class="w-12 h-12 bg-[#576B95] rounded-lg flex items-center justify-center mr-4">
              <svg class="w-7 h-7 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 2a3 3 0 00-3 3v7a3 3 0 006 0V5a3 3 0 00-3-3zM5 10v2a7 7 0 0014 0v-2M12 19v3m-4 0h8"/>
              </svg>
            </div>
            <div>
              <h2 class="text-xl font-bold text-[#000000e6]">语音转文字（可选）</h2>
              <p class="text-sm text-[#7F7F7F]">提前处理全部语音，进入聊天后会直接显示在语音下方</p>
            </div>
          </div>

          <div class="rounded-xl border border-[#E5E9E7] bg-[#F8FAF9] p-4">
            <div class="flex items-start justify-between gap-4">
              <div>
                <div class="text-sm font-semibold text-[#26332B]">本地处理，不上传语音</div>
                <p class="mt-1 text-xs leading-5 text-[#6F7E74]">
                  已由微信转写的语音会直接复用数据库文字；其余语音才会交给本地 Whisper。您也可以跳过，之后在聊天页右侧面板继续。
                </p>
              </div>
              <button
                type="button"
                class="shrink-0 text-xs text-[#576B95] hover:text-[#07C160] disabled:opacity-50"
                :disabled="voiceOnboardingLoading"
                @click="refreshVoiceOnboarding"
              >刷新状态</button>
            </div>
          </div>

          <div v-if="voiceOnboardingLoading && !voiceOnboardingStatus" class="py-10 text-center text-sm text-[#7F7F7F]">
            正在检查本地模型…
          </div>

          <template v-else>
            <div class="mt-5 rounded-xl border border-[var(--app-border)] bg-[var(--app-surface-bg)] p-4">
              <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <h3 class="text-sm font-semibold text-[var(--app-text-primary)]">选择推理设备</h3>
                  <p class="mt-1 text-xs text-[var(--app-text-muted)]">CPU 兼容所有设备；NVIDIA GPU 使用 CUDA 加速，失败会自动回退 CPU。</p>
                </div>
                <div class="flex shrink-0 overflow-hidden rounded-md border border-[var(--app-border)]" role="radiogroup" aria-label="语音转文字推理设备">
                  <button
                    type="button"
                    role="radio"
                    data-testid="voice-onboarding-device-cpu"
                    :aria-checked="voiceOnboardingRequestedDevice === 'cpu'"
                    :class="voiceOnboardingRequestedDevice === 'cpu' ? 'bg-[var(--app-surface-muted)] text-[var(--app-accent)]' : 'text-[var(--app-text-secondary)] hover:bg-[var(--app-neutral-btn-hover)]'"
                    :disabled="voiceOnboardingDeviceBusy || voiceOnboardingLoading || voiceBatchRunning || voiceModelBusy || voiceOnboardingDeviceLocked"
                    class="px-3 py-1.5 text-xs font-medium transition disabled:cursor-not-allowed disabled:opacity-50"
                    @click="setVoiceOnboardingDevice('cpu')"
                  >CPU</button>
                  <button
                    type="button"
                    role="radio"
                    data-testid="voice-onboarding-device-cuda"
                    :aria-checked="voiceOnboardingRequestedDevice === 'cuda'"
                    :class="voiceOnboardingRequestedDevice === 'cuda' ? 'bg-[var(--app-surface-muted)] text-[var(--app-accent)]' : 'text-[var(--app-text-secondary)] hover:bg-[var(--app-neutral-btn-hover)]'"
                    :disabled="voiceOnboardingDeviceBusy || voiceOnboardingLoading || voiceBatchRunning || voiceModelBusy || voiceOnboardingDeviceLocked || !voiceOnboardingCudaAvailable"
                    :title="voiceOnboardingCudaAvailable ? '使用 NVIDIA CUDA 加速' : (voiceOnboardingCudaReason || '未检测到可用的 NVIDIA CUDA 设备')"
                    class="border-l border-[var(--app-border)] px-3 py-1.5 text-xs font-medium transition disabled:cursor-not-allowed disabled:opacity-50"
                    @click="setVoiceOnboardingDevice('cuda')"
                  >NVIDIA GPU</button>
                </div>
              </div>
              <p v-if="voiceOnboardingDeviceLocked" class="mt-2 text-xs text-[var(--app-text-secondary)]">推理设备由 WECHAT_TOOL_WHISPER_DEVICE 环境变量固定，无法在这里切换。</p>
              <p v-else-if="voiceOnboardingStatus?.fallbackReason" class="mt-2 text-xs text-[var(--app-text-secondary)]">{{ voiceOnboardingStatus.fallbackReason }}</p>
              <p v-else-if="!voiceOnboardingCudaAvailable && voiceOnboardingCudaReason" class="mt-2 text-xs text-[var(--app-text-secondary)]">{{ voiceOnboardingCudaReason }}</p>
            </div>

            <div class="mt-5">
              <div class="mb-2 flex items-center justify-between">
                <h3 class="text-sm font-semibold text-[var(--app-text-primary)]">选择模型</h3>
                <span class="text-xs text-[var(--app-text-muted)]">当前设备：{{ voiceOnboardingDeviceText }}</span>
              </div>
              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                <article
                  v-for="model in voiceOnboardingModels"
                  :key="model.id"
                  :aria-current="model.selected ? 'true' : undefined"
                  class="flex min-h-[108px] min-w-0 flex-col rounded-[9px] border p-3 transition"
                  :class="model.selected ? 'border-[var(--app-accent)] bg-[var(--app-surface-soft)]' : 'border-[var(--app-border)] bg-[var(--app-surface-bg)] hover:border-[var(--app-accent)]'"
                >
                  <div class="flex items-center justify-between gap-2">
                    <div class="flex min-w-0 items-center gap-1.5">
                      <span class="min-w-0 truncate text-[13px] font-semibold text-[var(--app-text-primary)]">{{ model.name }}</span>
                      <span v-if="model.selected" class="shrink-0 rounded-full bg-[var(--app-surface-muted)] px-1.5 py-0.5 text-[9px] font-medium text-[var(--app-accent)]">已选择</span>
                    </div>
                    <span class="shrink-0 text-[10px] font-medium" :class="voiceOnboardingModelStateClass(model)">
                      {{ voiceOnboardingModelStateText(model) }}
                    </span>
                  </div>
                  <div class="mt-1 text-[11px] text-[var(--app-text-muted)]">{{ model.size }} · {{ model.speed }}</div>

                  <div
                    v-if="isVoiceModelDownloading(model)"
                    data-testid="voice-onboarding-model-progress"
                    class="mt-2"
                  >
                    <div class="flex items-center justify-between gap-2 text-[10px] leading-relaxed">
                      <span class="text-[var(--app-text-secondary)]">{{ voiceModelDownloadStageText(model) }}</span>
                      <span class="tabular-nums text-[var(--app-accent)]">{{ voiceModelDownloadProgressText(model) }}</span>
                    </div>
                    <div
                      class="mt-1 h-1.5 overflow-hidden rounded-full bg-[var(--app-surface-muted)]"
                      role="progressbar"
                      :aria-label="`${model.name} 模型下载进度`"
                      aria-valuemin="0"
                      aria-valuemax="100"
                      :aria-valuenow="voiceModelDownloadPercent(model)"
                      :aria-valuetext="voiceModelDownloadProgressText(model)"
                    >
                      <div
                        class="h-full rounded-full bg-[var(--app-accent)] transition-[width] duration-200 ease-out"
                        :style="{ width: `${voiceModelDownloadPercent(model)}%` }"
                      />
                    </div>
                  </div>
                  <div v-if="model.downloadError" class="mt-1 text-[10px] leading-relaxed text-[var(--danger-color)]">{{ model.downloadError }}</div>
                  <div v-else-if="model.downloaded && !model.deletable" class="mt-1 text-[10px] leading-relaxed text-[var(--app-text-secondary)]">共享缓存可直接使用，但不会由本应用删除。</div>

                  <div class="mt-auto flex flex-wrap items-center justify-end gap-1.5 pt-2">
                    <button
                      v-if="model.downloaded && !model.selected"
                      type="button"
                      class="rounded-[5px] border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-2 py-1 text-[10px] font-medium text-[var(--app-accent)] transition hover:bg-[var(--app-neutral-btn-hover)] disabled:cursor-not-allowed disabled:opacity-50"
                      :disabled="voiceOnboardingModelDisabled(model)"
                      :title="voiceOnboardingModelTitle(model)"
                      @click="prepareVoiceOnboardingModel(model)"
                    >{{ isVoiceModelActionBusy(model.id, 'select') ? '选择中…' : '选择' }}</button>
                    <button
                      v-if="!model.downloaded && !isVoiceModelDeleting(model)"
                      type="button"
                      class="whitespace-nowrap rounded-[5px] bg-[var(--app-accent)] px-2 py-1 text-[10px] font-medium text-white transition hover:bg-[var(--app-accent-hover)] disabled:cursor-not-allowed disabled:opacity-40"
                      :disabled="voiceOnboardingModelDisabled(model)"
                      :title="voiceOnboardingModelTitle(model)"
                      @click="prepareVoiceOnboardingModel(model)"
                    >{{ voiceModelDownloadButtonText(model) }}</button>
                    <button
                      v-if="canDeleteVoiceOnboardingModel(model)"
                      type="button"
                      class="rounded-[5px] border border-[var(--app-border)] px-2 py-1 text-[10px] text-[var(--danger-color)] transition hover:bg-[var(--app-neutral-btn-hover)] disabled:cursor-not-allowed disabled:opacity-50"
                      :disabled="isVoiceModelDeleting(model)"
                      :title="isVoiceModelDownloading(model) || isVoiceModelActionBusy(model.id, 'download') ? `停止下载并删除 ${model.name}` : `删除本机上的 ${model.name}`"
                      @click="removeVoiceOnboardingModel(model)"
                    >{{ isVoiceModelDeleting(model) ? '删除中…' : (isVoiceModelDownloading(model) || isVoiceModelActionBusy(model.id, 'download') ? '停止并删除' : '删除') }}</button>
                  </div>
                </article>
              </div>
              <p v-if="voiceOnboardingModelLocked" class="mt-3 text-xs text-[var(--app-text-secondary)]">
                模型由 WECHAT_TOOL_WHISPER_MODEL 环境变量固定，只能准备当前指定模型。
              </p>
              <p v-if="voiceOnboardingError" class="mt-3 text-xs text-[var(--danger-color)]">{{ voiceOnboardingError }}</p>
              <p v-else-if="voiceModelDownloading" class="mt-3 text-xs text-[var(--app-accent)]">正在下载并准备模型，请保持网络连接…</p>
              <p v-else-if="voiceOnboardingStatus && !voiceOnboardingStatus.available" class="mt-3 text-xs text-[var(--app-text-secondary)]">
                {{ voiceOnboardingStatus.reason || '当前模型尚未准备好，请先点击上方模型下载。' }}
              </p>
              <p v-if="voiceOnboardingMessage" class="mt-2 text-xs text-[var(--app-accent)]">{{ voiceOnboardingMessage }}</p>
            </div>

            <div class="mt-4 text-xs">
              <div class="flex items-start justify-end gap-2">
                <label for="voice-onboarding-concurrency" class="font-medium text-[var(--app-text-secondary)]">并发线程数</label>
                <div class="text-right">
                  <div class="flex items-center justify-end gap-1.5">
                    <input
                      id="voice-onboarding-concurrency"
                      data-testid="voice-onboarding-concurrency"
                      type="number"
                      min="0"
                      step="1"
                      inputmode="numeric"
                      :value="voiceBatchConcurrencyDraft"
                      class="h-7 w-14 rounded-md border border-[var(--app-border)] bg-[var(--app-surface-bg)] px-1.5 text-center text-xs tabular-nums text-[var(--app-text-primary)] outline-none focus:border-[var(--app-accent)] disabled:cursor-not-allowed disabled:opacity-50"
                      :class="voiceBatchConcurrencyError ? 'border-[var(--danger-color)]' : ''"
                      :disabled="voiceBatchRunning || voiceOnboardingLoading || voiceModelBusy"
                      :aria-invalid="voiceBatchConcurrencyError ? 'true' : 'false'"
                      :aria-describedby="voiceBatchConcurrencyError ? 'voice-onboarding-concurrency-hint voice-onboarding-concurrency-error' : 'voice-onboarding-concurrency-hint'"
                      title="0 自动，输入正整数"
                      @input="onVoiceBatchConcurrencyInput"
                      @blur="commitVoiceBatchConcurrency"
                      @keydown.enter.prevent="commitVoiceBatchConcurrency"
                    >
                    <span id="voice-onboarding-concurrency-hint" class="text-[var(--app-text-secondary)]">0 自动，输入正整数</span>
                  </div>
                  <p v-if="voiceBatchConcurrencyError" id="voice-onboarding-concurrency-error" class="mt-1 text-[10px] text-[var(--danger-color)]" role="alert">
                    {{ voiceBatchConcurrencyError }}
                  </p>
                </div>
              </div>
            </div>

            <div v-if="voiceOnboardingBatch && voiceOnboardingBatch.status !== 'idle'" class="mt-5 rounded-xl border border-[#D8E9DF] bg-white p-4">
              <div class="flex items-center justify-between gap-4 text-sm">
                <span class="font-medium text-[#26332B]">{{ voiceBatchStatusText }}</span>
                <div class="flex items-center gap-2">
                  <span v-if="voiceBatchActualConcurrency" class="rounded-full bg-[var(--app-surface-muted)] px-2 py-0.5 text-[10px] font-medium text-[var(--app-accent)]">并发 {{ voiceBatchActualConcurrency }}</span>
                  <span class="font-mono text-[#576B95]">{{ Number(voiceOnboardingBatch.percent || 0) }}%</span>
                </div>
              </div>
              <div class="mt-2 h-2 overflow-hidden rounded-full bg-[#E5EFE9]">
                <div class="h-full rounded-full bg-[#07C160] transition-[width] duration-300" :style="{ width: `${Number(voiceOnboardingBatch.percent || 0)}%` }" />
              </div>
              <div class="mt-3 grid grid-cols-2 gap-2 text-center sm:grid-cols-4">
                <div><div class="text-base font-semibold text-[#26332B]">{{ voiceOnboardingBatch.completed || 0 }}/{{ voiceOnboardingBatch.total || 0 }}</div><div class="text-[10px] text-[#7F7F7F]">已处理</div></div>
                <div><div class="text-base font-semibold text-[#078A45]">{{ voiceOnboardingBatch.success || 0 }}</div><div class="text-[10px] text-[#7F7F7F]">成功</div></div>
                <div><div class="text-base font-semibold text-[#576B95]">{{ voiceOnboardingBatch.native || 0 }}</div><div class="text-[10px] text-[#7F7F7F]">微信原生</div></div>
                <div><div class="text-base font-semibold text-[#C83C3C]">{{ voiceOnboardingBatch.failed || 0 }}</div><div class="text-[10px] text-[#7F7F7F]">失败</div></div>
              </div>
              <p v-if="voiceOnboardingBatch.warning" class="mt-3 text-xs text-[#A06A19]">{{ voiceOnboardingBatch.warning }}</p>
              <p v-if="voiceOnboardingBatch.error" class="mt-3 text-xs text-[#C83C3C]">{{ voiceOnboardingBatch.error }}</p>
            </div>
          </template>

          <div class="mt-6 flex flex-wrap items-center gap-3 border-t border-[#EDEDED] pt-5">
            <button type="button" data-testid="decrypt-step-back" @click="goBackFromCurrentStep" class="inline-flex items-center px-4 py-2.5 text-[#5B6B60] rounded-lg font-medium hover:bg-[#F0F5F1] hover:text-[#07C160] transition-colors duration-200">
              <svg class="w-4 h-4 mr-1.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7"/></svg>
              上一步
            </button>
            <div class="flex-1"></div>
            <button type="button" @click="skipToChat" class="inline-flex items-center px-4 py-2.5 text-[#7F7F7F] rounded-lg font-medium hover:bg-[#F0F5F1] hover:text-[#07C160]">跳过，查看聊天记录</button>
            <button
              v-if="voiceBatchRunning"
              type="button"
              @click="cancelVoiceOnboardingBatch"
              class="inline-flex items-center px-5 py-2.5 border border-[#E8C6C6] text-[#C83C3C] rounded-lg font-medium hover:bg-[#FFF5F5]"
            >停止转换</button>
            <button
              v-else
              type="button"
              :disabled="!voiceOnboardingStatus?.available || voiceModelBusy || voiceOnboardingLoading || voiceOnboardingDeviceBusy"
              @click="startVoiceOnboardingBatch()"
              class="inline-flex items-center px-6 py-2.5 bg-[#07C160] text-white rounded-lg font-medium hover:bg-[#06AD56] disabled:cursor-not-allowed disabled:opacity-50"
            >{{ voiceOnboardingBatch?.status === 'done' ? '再次扫描全部语音' : '本地批量转文字' }}</button>
          </div>
        </div>
      </div>

      <!-- 警告渲染 -->
      <transition name="fade">
        <ErrorNotice v-if="warning && warningIsError" :message="warning" :mask-message="privacy.privacyMode" class="mt-6" />
        <div v-else-if="warning" class="bg-amber-50 border border-amber-200 rounded-lg p-4 mt-6 flex items-start">
          <svg class="h-5 w-5 mr-2 flex-shrink-0 text-amber-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/>
          </svg>
          <div>
            <p class="font-semibold text-amber-800">温馨提示</p>
            <p class="text-sm mt-1 text-amber-700">{{ warning }}</p>
          </div>
        </div>
      </transition>
    
      <details v-if="databaseFailures.length" class="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-4">
        <summary class="cursor-pointer text-sm font-semibold text-amber-800">数据库解密详情（{{ databaseFailures.length }} 个未完成）</summary>
        <ul class="mt-3 space-y-2 text-sm text-amber-900">
          <li v-for="item in databaseFailures" :key="item.id">
            <strong>{{ item.name }}</strong>：{{ item.error }}
            <span v-if="item.authenticated">（密钥认证已通过）</span>
          </li>
        </ul>
      </details>

      <!-- 错误提示 -->
      <transition name="fade">
        <ErrorNotice v-if="error" :message="error" :mask-message="privacy.privacyMode" class="mt-6 animate-shake" />
      </transition>
    </div>

    <GuideDialog
      :open="guideDialog.open"
      :eyebrow="guideDialog.eyebrow"
      :title="guideDialog.title"
      :description="guideDialog.description"
      :details="guideDialog.details"
      :note="guideDialog.note"
      :error-message="guideDialog.errorMessage"
      :primary-label="guideDialog.primaryLabel"
      :secondary-label="guideDialog.secondaryLabel"
      :tone="guideDialog.tone"
      @primary="settleGuideDialog(true)"
      @secondary="settleGuideDialog(false)"
      @close="settleGuideDialog(false)"
    />
  </div>
</template>

<style scoped>
/* 动画效果 */
.fade-enter-active, .fade-leave-active {
  transition: opacity 0.3s ease;
}

.fade-enter-from, .fade-leave-to {
  opacity: 0;
}

@keyframes shake {
  0%, 100% { transform: translateX(0); }
  10%, 30%, 50%, 70%, 90% { transform: translateX(-5px); }
  20%, 40%, 60%, 80% { transform: translateX(5px); }
}

.animate-shake {
  animation: shake 0.5s ease-in-out;
}

/* 隐藏 number 输入框原生上下箭头（改用自定义 −/+ 步进器） */
.spin-none::-webkit-inner-spin-button,
.spin-none::-webkit-outer-spin-button {
  -webkit-appearance: none;
  margin: 0;
}
.spin-none {
  -moz-appearance: textfield;
}
</style>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue'
import { useApi } from '~/composables/useApi'
import { usePrivacyStore } from '~/stores/privacy'
import { normalizeWechatInstallPath, readStoredWechatInstallPath } from '~/lib/wechat-install-path'

const {
  decryptDatabase,
  saveMediaKeys,
  getSavedKeys,
  getKeys,
  getImageKey,
  getImageKeyMemory,
  getPlatformCapabilities,
  getVoiceTranscriptionStatus,
  setVoiceTranscriptionDevice,
  setVoiceTranscriptionModel,
  downloadVoiceTranscriptionModel,
  getVoiceTranscriptionModelDownload,
  deleteVoiceTranscriptionModel,
  startVoiceTranscriptionBatch,
  getLatestVoiceTranscriptionBatch,
  getVoiceTranscriptionBatch,
  cancelVoiceTranscriptionBatch,
} = useApi()

const privacy = usePrivacyStore()
const manualDbKey = ref(null)
const loading = ref(false)
const error = ref('')
const warning = ref('') // 警告，用于密钥提示
const warningIsError = computed(() => !String(warning.value || '').startsWith('解密部分成功：') && /失败|错误|异常|中断/.test(String(warning.value || '')))
const currentStep = ref(0)
const mediaAccount = ref('')
const activeKeyAccount = ref('')
const isGettingDbKey = ref(false)
let dbKeyRequestRevision = 0
let dbKeyRequestController = null
const platformCapabilities = ref({ platform: '' })
const platformCapabilitiesLoaded = ref(false)
const platformCapabilitiesError = ref('')
const imageKeyMemoryScanChecking = computed(() => !platformCapabilitiesLoaded.value)
const imageKeyMemoryScanSupported = computed(() => {
  if (!platformCapabilitiesLoaded.value || platformCapabilitiesError.value) return false
  return platformCapabilities.value?.image_key_memory_scan === true
})
const imageKeyMemoryScanNote = computed(() => String(
  (!platformCapabilitiesLoaded.value && '正在检测当前平台的图片密钥扫描资源...')
  || platformCapabilitiesError.value
  || platformCapabilities.value?.image_key_memory_scan_note
  || '后端未提供图片密钥扫描能力，请检查后端能力检测结果。'
))
const DB_KEY_PERSISTENCE_WARNING = '数据库密钥未通过 session/message 跨库认证或保存失败；请查看失败详情，确认账号密钥及数据目录写入权限。'
const guideDialog = reactive({
  open: false,
  eyebrow: '操作提示',
  title: '',
  description: '',
  details: [],
  note: '',
  errorMessage: '',
  primaryLabel: '我知道了，继续',
  secondaryLabel: '',
  tone: 'guide'
})
let guideDialogResolve = null

const requestGuideDialog = (options) => new Promise((resolve) => {
  if (guideDialogResolve) guideDialogResolve(false)
  Object.assign(guideDialog, {
    open: true,
    eyebrow: '操作提示',
    title: '',
    description: '',
    details: [],
    note: '',
    errorMessage: '',
    primaryLabel: '我知道了，继续',
    secondaryLabel: '',
    tone: 'guide',
    ...options
  })
  guideDialogResolve = resolve
})

const settleGuideDialog = (confirmed) => {
  const resolve = guideDialogResolve
  guideDialogResolve = null
  guideDialog.open = false
  resolve?.(!!confirmed)
}

// 步骤定义
const steps = [
  { title: '数据库解密' },
  { title: '填写图片密钥' },
  { title: '图片解密' },
  { title: '表情下载' },
  { title: '语音转文字' }
]

const voiceOnboardingStatus = ref(null)
const voiceOnboardingBatch = ref(null)
const voiceBatchConcurrency = ref(0)
const voiceBatchConcurrencyDraft = ref('0')
const voiceBatchConcurrencyError = ref('')
const voiceBatchConcurrencyBadInput = ref(false)
const voiceOnboardingLoading = ref(false)
const voiceOnboardingDeviceBusy = ref(false)
const voiceOnboardingError = ref('')
const voiceOnboardingMessage = ref('')
const voiceModelAction = ref({ id: '', type: '' })
const voiceModelDeletePendingIds = ref([])
const voiceModelDownloadGenerations = new Map()
const voiceModelDownloadStartPromises = new Map()
const voiceModelObservationEpochs = new Map()
let voiceOnboardingRefreshRevision = 0
let voiceOnboardingLifecycleEpoch = 0
let voiceOnboardingDisposed = false
let voiceModelPollTimer = null
let voiceBatchPollTimer = null
const voiceOnboardingModels = computed(() => Array.isArray(voiceOnboardingStatus.value?.models)
  ? voiceOnboardingStatus.value.models
  : [])
const normalizeVoiceModelDownloadPercent = (value) => {
  const percent = Number(value)
  return Number.isFinite(percent) ? Math.max(0, Math.min(100, Math.round(percent))) : 0
}
const normalizeVoiceModelDownloadBytes = (value) => {
  const bytes = Number(value)
  return Number.isFinite(bytes) ? Math.max(0, bytes) : 0
}
const formatVoiceModelBytes = (value) => {
  const bytes = normalizeVoiceModelDownloadBytes(value)
  if (bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let size = bytes
  let unitIndex = 0
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024
    unitIndex += 1
  }
  const digits = size >= 100 || unitIndex === 0 ? 0 : size >= 10 ? 1 : 2
  return `${size.toFixed(digits)} ${units[unitIndex]}`
}
const isVoiceModelDownloading = (model) => ['queued', 'running'].includes(String(model?.downloadStatus || '').toLowerCase())
const isVoiceModelDeletePending = (modelId) => voiceModelDeletePendingIds.value.includes(String(modelId || '').trim())
const isVoiceModelServerDeleting = (model) => String(model?.downloadStage || '').trim().toLowerCase() === 'cancelling'
const isVoiceModelDeleting = (model) => isVoiceModelDeletePending(model?.id) || isVoiceModelServerDeleting(model)
const setVoiceModelDeletePending = (modelId, pending) => {
  const id = String(modelId || '').trim()
  if (!id) return
  const ids = new Set(voiceModelDeletePendingIds.value)
  if (pending) ids.add(id)
  else ids.delete(id)
  voiceModelDeletePendingIds.value = [...ids]
}
const voiceModelDownloadGeneration = (modelId) => voiceModelDownloadGenerations.get(String(modelId || '').trim()) || 0
const invalidateVoiceModelDownload = (modelId) => {
  const id = String(modelId || '').trim()
  const generation = voiceModelDownloadGeneration(id) + 1
  voiceModelDownloadGenerations.set(id, generation)
  return generation
}
const voiceModelObservationEpoch = (modelId) => voiceModelObservationEpochs.get(String(modelId || '').trim()) || 0
const invalidateVoiceModelObservation = (modelId) => {
  const id = String(modelId || '').trim()
  const epoch = voiceModelObservationEpoch(id) + 1
  voiceModelObservationEpochs.set(id, epoch)
  return epoch
}
const beginVoiceModelRefreshObservations = () => new Map(voiceOnboardingModels.value
  .map((model) => String(model?.id || '').trim())
  .filter(Boolean)
  .map((id) => [id, invalidateVoiceModelObservation(id)]))
const isVoiceOnboardingLifecycleActive = (epoch) => (
  !voiceOnboardingDisposed && epoch === voiceOnboardingLifecycleEpoch
)
const isVoiceModelActionBusy = (modelId, type = '') => {
  const action = voiceModelAction.value
  if (!type) return action.id === String(modelId || '')
  return action.id === String(modelId || '') && action.type === type
}
const voiceModelDownloading = computed(() => (
  voiceModelAction.value.type === 'download'
  || voiceOnboardingModels.value.some(isVoiceModelDownloading)
))
const voiceModelBusy = computed(() => (
  !!voiceModelAction.value.id
  || voiceModelDeletePendingIds.value.length > 0
  || voiceOnboardingModels.value.some((model) => isVoiceModelDownloading(model) || isVoiceModelDeleting(model))
))
const voiceOnboardingRequestedDevice = computed(() => {
  const device = String(voiceOnboardingStatus.value?.requestedDevice || voiceOnboardingStatus.value?.device || 'cpu')
  return device === 'cuda' ? 'cuda' : 'cpu'
})
const voiceOnboardingDeviceText = computed(() => voiceOnboardingRequestedDevice.value === 'cuda' ? 'NVIDIA GPU' : 'CPU')
const voiceOnboardingDeviceLocked = computed(() => String(voiceOnboardingStatus.value?.deviceSource || '') === 'env')
const voiceOnboardingCudaAvailable = computed(() => voiceOnboardingStatus.value?.cuda?.available === true)
const voiceOnboardingCudaReason = computed(() => String(voiceOnboardingStatus.value?.cuda?.reason || '').trim())
const voiceBatchRunning = computed(() => ['queued', 'running'].includes(String(voiceOnboardingBatch.value?.status || '')))
const normalizeVoiceBatchConcurrency = (value) => {
  const concurrency = Number(value)
  return Number.isInteger(concurrency) && concurrency >= 0 ? concurrency : 0
}
const parseVoiceBatchConcurrencyDraft = (value) => {
  const draft = String(value ?? '').trim()
  if (!draft) return { valid: true, value: 0 }
  const concurrency = Number(draft)
  return Number.isInteger(concurrency) && concurrency >= 0
    ? { valid: true, value: concurrency }
    : { valid: false, value: null }
}
const syncVoiceBatchConcurrencyDraft = (value) => {
  const concurrency = normalizeVoiceBatchConcurrency(value)
  voiceBatchConcurrency.value = concurrency
  voiceBatchConcurrencyDraft.value = String(concurrency)
  voiceBatchConcurrencyError.value = ''
  voiceBatchConcurrencyBadInput.value = false
}
const onVoiceBatchConcurrencyInput = (event) => {
  voiceBatchConcurrencyDraft.value = String(event?.target?.value ?? '')
  voiceBatchConcurrencyBadInput.value = event?.target?.validity?.badInput === true
  if (!voiceBatchConcurrencyBadInput.value && parseVoiceBatchConcurrencyDraft(voiceBatchConcurrencyDraft.value).valid) {
    voiceBatchConcurrencyError.value = ''
  }
}
const commitVoiceBatchConcurrency = (event) => {
  if (voiceBatchRunning.value || voiceOnboardingLoading.value || voiceModelBusy.value) return false
  const parsed = parseVoiceBatchConcurrencyDraft(voiceBatchConcurrencyDraft.value)
  if (voiceBatchConcurrencyBadInput.value || event?.target?.validity?.badInput === true || !parsed.valid) {
    voiceBatchConcurrencyError.value = '不支持：请输入 0 或正整数'
    return false
  }
  voiceBatchConcurrency.value = parsed.value
  voiceBatchConcurrencyDraft.value = String(parsed.value)
  if (event?.target) event.target.value = String(parsed.value)
  voiceBatchConcurrencyError.value = ''
  voiceBatchConcurrencyBadInput.value = false
  return true
}
const voiceBatchActualConcurrency = computed(() => normalizeVoiceBatchConcurrency(voiceOnboardingBatch.value?.concurrency))
const applyVoiceOnboardingBatch = (job) => {
  voiceOnboardingBatch.value = job && typeof job === 'object' ? job : { status: 'idle', percent: 0 }
  if (job && Object.prototype.hasOwnProperty.call(job, 'requestedConcurrency')) {
    syncVoiceBatchConcurrencyDraft(job.requestedConcurrency)
  }
}
const voiceOnboardingModelLocked = computed(() => String(voiceOnboardingStatus.value?.modelSettingSource || '') === 'env')
const voiceOnboardingModelDisabled = (model) => (
  !model?.id
  || voiceModelBusy.value
  || voiceOnboardingDeviceBusy.value
  || voiceOnboardingLoading.value
  || voiceBatchRunning.value
  || ['queued', 'running'].includes(String(model?.downloadStatus || ''))
  || (!model?.downloaded && model?.downloadable === false)
  || (voiceOnboardingModelLocked.value && !model?.selected)
  || (model?.selected && model?.downloaded)
)
const voiceOnboardingModelTitle = (model) => {
  if (voiceBatchRunning.value) return '批量转写运行时不能切换或下载模型'
  if (voiceOnboardingModelLocked.value && !model?.selected) return '模型由启动环境变量固定'
  if (!model?.downloaded && model?.downloadable === false) return model?.reason || '当前模型不可下载'
  if (model?.selected && model?.downloaded) return '当前模型已准备好'
  return model?.downloaded ? `选择 ${model?.name || model?.id}` : `下载 ${model?.name || model?.id}`
}
const voiceModelDownloadPercent = (model) => normalizeVoiceModelDownloadPercent(model?.downloadPercent)
const voiceModelDownloadStageText = (model) => {
  if (String(model?.downloadStatus || '').toLowerCase() === 'queued') return '等待下载'
  const stage = String(model?.downloadStage || '').trim().toLowerCase()
  if (stage === 'cancelling') return '正在停止'
  if (/prepar|metadata|resolv/.test(stage)) return '准备下载'
  if (/final|install|validat|verify/.test(stage)) return '正在校验模型'
  return '正在下载'
}
const voiceModelDownloadProgressText = (model) => {
  const percent = voiceModelDownloadPercent(model)
  const downloadedBytes = normalizeVoiceModelDownloadBytes(model?.downloadedBytes)
  const totalBytes = normalizeVoiceModelDownloadBytes(model?.totalBytes)
  if (totalBytes > 0) return `${percent}% · ${formatVoiceModelBytes(downloadedBytes)} / ${formatVoiceModelBytes(totalBytes)}`
  if (downloadedBytes > 0) return `${formatVoiceModelBytes(downloadedBytes)} 已下载`
  return voiceModelDownloadStageText(model)
}
const voiceModelDownloadButtonText = (model) => {
  if (isVoiceModelDownloading(model)) {
    const stage = voiceModelDownloadStageText(model)
    return normalizeVoiceModelDownloadBytes(model?.totalBytes) > 0
      ? `${stage} ${voiceModelDownloadPercent(model)}%`
      : stage
  }
  if (isVoiceModelActionBusy(model?.id, 'download')) return '准备下载…'
  return '下载'
}
const voiceOnboardingModelStateText = (model) => {
  const status = String(model?.downloadStatus || '').toLowerCase()
  if (isVoiceModelDeleting(model)) return '正在删除'
  if (isVoiceModelActionBusy(model?.id, 'download')) return '准备下载'
  if (status === 'queued') return '等待下载'
  if (String(model?.downloadStage || '').toLowerCase() === 'cancelling') return '正在停止'
  if (status === 'running') return `下载 ${voiceModelDownloadPercent(model)}%`
  if (model?.downloaded) return model?.source === 'external-cache' ? '共享缓存' : '已下载'
  if (status === 'error') return '下载失败'
  return model?.downloadable ? '需下载' : '不可用'
}
const voiceOnboardingModelStateClass = (model) => {
  const status = String(model?.downloadStatus || '').toLowerCase()
  if (isVoiceModelDownloading(model) || model?.downloaded) return 'text-[var(--app-accent)]'
  if (status === 'error') return 'text-[var(--danger-color)]'
  return 'text-[var(--app-text-muted)]'
}
const canDeleteVoiceOnboardingModel = (model) => !!model?.id && (
  model.deletable
  || isVoiceModelDownloading(model)
  || isVoiceModelActionBusy(model.id, 'download')
  || isVoiceModelDeleting(model)
)
const applyVoiceOnboardingStatus = (status, { observationEpochs = null } = {}) => {
  if (voiceOnboardingDisposed || !status || typeof status !== 'object') return
  const selectedModel = String(status.model || '').trim()
  const currentModels = new Map(voiceOnboardingModels.value.map((model) => [model.id, model]))
  const models = (Array.isArray(status.models) ? status.models : []).map((item) => {
    const id = String(item?.id || '').trim()
    const expectedObservationEpoch = observationEpochs?.get(id)
    if (
      expectedObservationEpoch !== undefined
      && expectedObservationEpoch !== voiceModelObservationEpoch(id)
      && currentModels.has(id)
    ) return currentModels.get(id)
    const deleting = isVoiceModelDeletePending(id)
    const serverDeleting = String(item?.downloadStage || '').trim().toLowerCase() === 'cancelling'
    const downloaded = !deleting && item?.downloaded === true
    let downloadStatus = String(item?.downloadStatus || 'idle').trim().toLowerCase()
    if (deleting && !serverDeleting) downloadStatus = 'idle'
    if ((!downloaded && downloadStatus === 'done') || (downloaded && downloadStatus === 'error')) downloadStatus = 'idle'
    const active = ['queued', 'running'].includes(downloadStatus)
    return {
      ...item,
      id,
      name: String(item?.name || id).trim() || id,
      selected: item?.selected === true || id === selectedModel,
      downloaded,
      downloadable: item?.downloadable !== false,
      deletable: item?.deletable !== false,
      downloadStatus,
      downloadError: downloadStatus === 'error' ? String(item?.downloadError || '').trim() : '',
      downloadJobId: active ? String(item?.downloadJobId || '').trim() : '',
      downloadPercent: normalizeVoiceModelDownloadPercent(item?.downloadPercent),
      downloadedBytes: normalizeVoiceModelDownloadBytes(item?.downloadedBytes),
      totalBytes: normalizeVoiceModelDownloadBytes(item?.totalBytes),
      downloadStage: String(item?.downloadStage || '').trim(),
    }
  }).filter((item) => item.id)
  voiceOnboardingStatus.value = { ...status, models }
  scheduleVoiceModelPoll()
}
const updateVoiceOnboardingModelDownload = (modelId, job) => {
  const id = String(modelId || '').trim()
  if (!voiceOnboardingStatus.value || isVoiceModelDeletePending(id)) return
  const status = String(job?.status || 'idle').trim().toLowerCase()
  const active = ['queued', 'running'].includes(status)
  voiceOnboardingStatus.value = {
    ...voiceOnboardingStatus.value,
    models: voiceOnboardingModels.value.map((model) => model.id === id
      ? {
          ...model,
          downloadStatus: status,
          downloadError: String(job?.error || '').trim(),
          downloadJobId: active ? String(job?.jobId || model.downloadJobId || '').trim() : '',
          downloadPercent: normalizeVoiceModelDownloadPercent(job?.percent),
          downloadedBytes: normalizeVoiceModelDownloadBytes(job?.downloadedBytes),
          totalBytes: normalizeVoiceModelDownloadBytes(job?.totalBytes),
          downloadStage: String(job?.stage || '').trim(),
        }
      : model),
  }
}
const clearVoiceOnboardingModelDownloadState = (modelId) => {
  const id = String(modelId || '').trim()
  if (!voiceOnboardingStatus.value) return
  voiceOnboardingStatus.value = {
    ...voiceOnboardingStatus.value,
    models: voiceOnboardingModels.value.map((model) => model.id === id
      ? {
          ...model,
          downloaded: false,
          downloadStatus: 'idle',
          downloadError: '',
          downloadJobId: '',
          downloadPercent: 0,
          downloadedBytes: 0,
          totalBytes: 0,
          downloadStage: '',
        }
      : model),
  }
}
const voiceBatchStatusText = computed(() => {
  const status = String(voiceOnboardingBatch.value?.status || '')
  if (status === 'queued') return '等待开始'
  if (status === 'running') return '正在转换全部语音'
  if (status === 'done') return '语音转换完成'
  if (status === 'cancelled') return '已停止转换'
  if (status === 'error') return '转换任务失败'
  return '语音转换'
})

// 表单数据
const formData = reactive({
  key: '',
  db_storage_path: '',
  wechat_install_path: ''
})

// 表单错误
const formErrors = reactive({
  key: '',
  db_storage_path: ''
})

// 图片密钥相关
const mediaKeys = reactive({
  xor_key: '',
  aes_key: ''
})

// 手动输入图片密钥
const manualKeys = reactive({
  xor_key: '',
  aes_key: ''
})
const imageKeysVerified = ref(false)
const imageKeyInputOrigin = ref('empty')
const imageMemoryScanState = ref('idle')
const imageMemoryScanMessage = ref('')
const imageKeyPendingCount = ref(0)
const imageMemoryScanPending = ref(false)
const isImageKeyAcquisitionPending = computed(() => imageKeyPendingCount.value > 0)
const isScanningImageKeyMemory = computed(() => imageMemoryScanPending.value)
let imageKeyRequestRevision = 0
let ensureKeysRevision = 0
const manualKeyErrors = reactive({
  xor_key: '',
  aes_key: ''
})

const normalizeAccountId = (value) => String(value || '').trim()
const normalizeImageKeyPath = (value) => String(value || '')
  .trim()
  .replace(/\//g, '\\')
  .replace(/[\\]+$/, '')
  .toLowerCase()
const imageKeyAccountDirName = (value) => {
  const normalized = String(value || '').trim().replace(/[\\/]+$/, '')
  return normalized ? String(normalized.split(/[\\/]/).pop() || '').trim() : ''
}
const imageKeyAccountVariants = (value) => {
  const normalized = normalizeAccountId(value).toLowerCase()
  if (!normalized) return new Set()
  const variants = new Set([normalized])
  const suffixMatch = /^(wxid_[^_\s]+)_[0-9a-f]{4}$/i.exec(normalized)
  if (suffixMatch) variants.add(suffixMatch[1].toLowerCase())
  return variants
}
const imageKeyAccountsMatch = (left, right) => {
  const leftVariants = imageKeyAccountVariants(left)
  const rightVariants = imageKeyAccountVariants(right)
  return [...leftVariants].some((value) => rightVariants.has(value))
}
const currentImageKeyAccount = () => normalizeAccountId(mediaAccount.value || activeKeyAccount.value)
const beginImageKeyRequest = (account, dbStoragePath) => {
  const context = {
    id: ++imageKeyRequestRevision,
    account: normalizeAccountId(account),
    dbStoragePath: String(dbStoragePath || '').trim()
  }
  imageKeyPendingCount.value += 1
  return context
}
const finishImageKeyRequest = () => {
  imageKeyPendingCount.value = Math.max(0, imageKeyPendingCount.value - 1)
}
const invalidateImageKeyRequests = () => {
  imageKeyRequestRevision += 1
}
const imageKeyContextStillSelected = (context) => (
  currentImageKeyAccount() === context.account
  && normalizeImageKeyPath(formData.db_storage_path) === normalizeImageKeyPath(context.dbStoragePath)
)
const isCurrentImageKeyRequest = (context) => (
  context.id === imageKeyRequestRevision && imageKeyContextStillSelected(context)
)
const imageKeyResponseMatchesContext = (responseAccount, context) => {
  const canonical = normalizeAccountId(responseAccount)
  if (!canonical) return false
  const requestedDir = imageKeyAccountDirName(wxidDirFromDbStoragePath(context.dbStoragePath))
  return imageKeyAccountsMatch(canonical, context.account) || imageKeyAccountsMatch(canonical, requestedDir)
}
const logDecryptDebug = (phase, metrics = {}) => {
  // Backend text, paths and exception stacks may contain private profile data.
  const counts = Object.fromEntries(Object.entries(metrics).filter(([, value]) =>
    typeof value === 'boolean' || Number.isSafeInteger(value)))
  if (process.client) window.wechatDesktop?.logDebug?.('decrypt-page', phase, counts)
  console.info(`[decrypt-page] ${phase}`, counts)
}

const normalizeXorKey = (value) => {
  const raw = String(value || '').trim()
  if (!raw) return { ok: false, value: '', message: '请输入 XOR 密钥' }
  const hex = raw.toLowerCase().replace(/^0x/, '')
  if (!/^[0-9a-f]{1,2}$/.test(hex)) return { ok: false, value: '', message: 'XOR 密钥格式无效（如 0xA5 或 A5）' }
  const n = parseInt(hex, 16)
  if (!Number.isFinite(n) || n < 0 || n > 255) return { ok: false, value: '', message: 'XOR 密钥必须在 0x00-0xFF 范围' }
  return { ok: true, value: `0x${n.toString(16).toUpperCase().padStart(2, '0')}`, message: '' }
}

const normalizeAesKey = (value) => {
  const raw = String(value || '').trim()
  if (!raw) return { ok: true, value: '', message: '' }
  if (raw.length < 16) return { ok: false, value: '', message: 'AES 密钥长度不足（至少 16 个字符）' }
  return { ok: true, value: raw.slice(0, 16), message: '' }
}

const normalizeCompleteImageKeys = (xorKey, aesKey) => {
  const xor = normalizeXorKey(xorKey)
  const aes = normalizeAesKey(aesKey)
  return {
    ok: xor.ok && aes.ok && !!aes.value,
    xor,
    aes
  }
}

const markImageKeysManual = () => {
  invalidateImageKeyRequests()
  imageKeyInputOrigin.value = 'manual'
  imageKeysVerified.value = false
  imageMemoryScanState.value = 'idle'
  imageMemoryScanMessage.value = ''
}

const wxidDirFromDbStoragePath = (value) => {
  const normalized = String(value || '').trim().replace(/[\\/]+$/, '')
  if (!normalized) return ''
  return /[\\/]db_storage$/i.test(normalized)
    ? normalized.replace(/[\\/]db_storage$/i, '')
    : ''
}

const scanImageKeyMemory = async () => {
  if (isImageKeyAcquisitionPending.value) return
  if (!imageKeyMemoryScanSupported.value) {
    imageMemoryScanState.value = 'error'
    imageMemoryScanMessage.value = imageKeyMemoryScanNote.value
    return
  }

  const account = currentImageKeyAccount()
  const dbStoragePath = String(formData.db_storage_path || '').trim()
  const wxidDir = wxidDirFromDbStoragePath(dbStoragePath)
  if (!account && !dbStoragePath && !wxidDir) {
    imageMemoryScanState.value = 'error'
    imageMemoryScanMessage.value = '无法定位当前账号目录，请先完成数据库解密。'
    return
  }

  const context = beginImageKeyRequest(account, dbStoragePath)
  imageMemoryScanPending.value = true
  imageMemoryScanState.value = 'loading'
  imageMemoryScanMessage.value = '正在扫描微信进程内存，请保持微信运行并打开几张聊天图片。'
  logDecryptDebug('image-memory-scan:start')

  try {
    const response = await getImageKeyMemory({
      account: account || null,
      db_storage_path: dbStoragePath,
      wxid_dir: wxidDir
    })
    if (!isCurrentImageKeyRequest(context)) {
      logDecryptDebug('image-memory-scan:stale-response', { request_id: context.id })
      return
    }
    const scannedKeys = normalizeCompleteImageKeys(
      response?.data?.xor_key,
      response?.data?.aes_key
    )
    const verified = response?.status === 0 && response?.data?.verified === true && scannedKeys.ok
    const accountMatches = imageKeyResponseMatchesContext(response?.data?.account, context)

    if (!verified || !accountMatches) {
      imageMemoryScanState.value = 'error'
      imageMemoryScanMessage.value = !accountMatches && verified
        ? '内存扫描结果不属于当前账号，已拒绝采用。'
        : String(response?.errmsg || '内存扫描未找到可验证的图片密钥，请打开图片后重试。')
      logDecryptDebug('image-memory-scan:invalid-response', {
        status: response?.status,
        verified: response?.data?.verified === true,
        account_matches: accountMatches
      })
      return
    }

    manualKeys.xor_key = scannedKeys.xor.value
    manualKeys.aes_key = scannedKeys.aes.value
    imageKeysVerified.value = true
    imageKeyInputOrigin.value = 'memory'
    imageMemoryScanState.value = 'success'
    imageMemoryScanMessage.value = '内存扫描完成，图片密钥已通过本地图片校验。'
    logDecryptDebug('image-memory-scan:success')
  } catch (e) {
    if (isCurrentImageKeyRequest(context)) {
      imageMemoryScanState.value = 'error'
      imageMemoryScanMessage.value = String(e?.message || '内存扫描失败，请确认微信正在运行后重试。')
      logDecryptDebug('image-memory-scan:error', { status: e?.status })
    }
  } finally {
    imageMemoryScanPending.value = false
    finishImageKeyRequest()
  }
}

const prefillKeysForAccount = async (account) => {
  const acc = normalizeAccountId(account)
  if (!acc) return
  const dbStoragePath = String(formData.db_storage_path || '').trim()
  const context = beginImageKeyRequest(acc, dbStoragePath)
  logDecryptDebug('prefill:start')
  try {
    const resp = await getSavedKeys({
      account: acc,
      db_storage_path: dbStoragePath
    })
    if (!resp || resp.status !== 'success') return
    const keys = resp.keys || {}

    const dbKey = String(keys.db_key || '').trim()
    if (imageKeyContextStillSelected(context) && dbKey && !String(formData.key || '').trim()) {
      formData.key = dbKey
    }

    if (!isCurrentImageKeyRequest(context) || imageKeyInputOrigin.value === 'manual') {
      logDecryptDebug('prefill:stale-image-response', { request_id: context.id })
      return
    }

    const xorKey = String(keys.image_xor_key || '').trim()
    const aesKey = String(keys.image_aes_key || '').trim()
    const cachedXor = normalizeXorKey(xorKey)
    const cachedAes = normalizeAesKey(aesKey)
    const cachedPair = normalizeCompleteImageKeys(xorKey, aesKey)
    if (cachedPair.ok) {
      manualKeys.xor_key = cachedPair.xor.value
      manualKeys.aes_key = cachedPair.aes.value
      imageKeysVerified.value = keys.image_key_verified === true
      imageKeyInputOrigin.value = 'prefill'
    } else if (xorKey || aesKey) {
      manualKeys.xor_key = cachedXor.ok ? cachedXor.value : ''
      manualKeys.aes_key = cachedAes.ok ? cachedAes.value : ''
      imageKeysVerified.value = false
      imageKeyInputOrigin.value = 'prefill'
    } else {
      imageKeysVerified.value = false
      imageKeyInputOrigin.value = 'empty'
    }
    logDecryptDebug('prefill:done', { db_key_present: !!dbKey })
  } catch (e) {
    if (isCurrentImageKeyRequest(context)) error.value = '读取已保存密钥失败：' + e.message
    logDecryptDebug('prefill:error', { status: e?.status })
  } finally {
    finishImageKeyRequest()
  }
}

const tryAutoFetchImageKeys = async (account) => {
  const acc = normalizeAccountId(account)
  if (!acc) return
  if (imageKeyInputOrigin.value === 'manual') {
    logDecryptDebug('auto-fetch:skip-manual-input')
    return
  }
  const existingKeys = normalizeCompleteImageKeys(manualKeys.xor_key, manualKeys.aes_key)
  if (existingKeys.ok && imageKeysVerified.value) {
    logDecryptDebug('auto-fetch:skip-existing')
    return
  }

  const dbStoragePath = String(formData.db_storage_path || '').trim()
  const context = beginImageKeyRequest(acc, dbStoragePath)
  warning.value = '正在自动解析并校验图片密钥，请稍候...'
  logDecryptDebug('auto-fetch:start')
  try {
    const imgRes = await getImageKey({
      account: acc,
      db_storage_path: dbStoragePath
    })
    logDecryptDebug('auto-fetch:response', { status: imgRes?.status })

    if (!isCurrentImageKeyRequest(context)) {
      logDecryptDebug('auto-fetch:stale-response', { request_id: context.id })
      return
    }

    const fetchedKeys = normalizeCompleteImageKeys(
      imgRes?.data?.xor_key,
      imgRes?.data?.aes_key
    )
    const verified = imgRes && imgRes.status === 0 && imgRes?.data?.verified === true && fetchedKeys.ok
    if (verified && imageKeyResponseMatchesContext(imgRes?.data?.account, context)) {
      manualKeys.xor_key = fetchedKeys.xor.value
      manualKeys.aes_key = fetchedKeys.aes.value
      imageKeysVerified.value = true
      imageKeyInputOrigin.value = 'auto'
      const successMessage = '已通过本地解析成功获取图片密钥！'
      warning.value = successMessage
      setTimeout(() => { if (warning.value === successMessage) warning.value = '' }, 3000)
    } else {
      warning.value = '本地解析图片密钥失败，您可以尝试手动填写。'
      logDecryptDebug('auto-fetch:invalid-response', {
        status: imgRes?.status,
        verified: imgRes?.data?.verified === true
      })
    }
  } catch (e) {
    if (isCurrentImageKeyRequest(context)) {
      warning.value = '本地解析图片密钥失败，请手动填写图片密钥。'
      logDecryptDebug('auto-fetch:error', { status: e?.status })
    }
  } finally {
    finishImageKeyRequest()
  }
}

const ensureKeysForAccount = async (account) => {
  const acc = normalizeAccountId(account)
  if (!acc) return
  const ensureRevision = ++ensureKeysRevision

  logDecryptDebug('ensure-keys:start', { ensure_revision: ensureRevision })
  if (activeKeyAccount.value && activeKeyAccount.value !== acc) {
    logDecryptDebug('ensure-keys:switch-account')
    clearManualKeys()
  }

  activeKeyAccount.value = acc
  const ensureContext = { account: acc, dbStoragePath: String(formData.db_storage_path || '').trim() }
  await prefillKeysForAccount(acc)
  if (ensureRevision !== ensureKeysRevision || activeKeyAccount.value !== acc || !imageKeyContextStillSelected(ensureContext)) {
    logDecryptDebug('ensure-keys:stale-after-prefill', {
      ensure_revision: ensureRevision,
      current_ensure_revision: ensureKeysRevision
    })
    return
  }
  if (imageKeyInputOrigin.value !== 'manual') {
    await tryAutoFetchImageKeys(acc)
  }
  logDecryptDebug('ensure-keys:done')
}

const isDbKeyRequestActive = (revision, controller) => (
  revision === dbKeyRequestRevision
  && controller === dbKeyRequestController
  && !controller.signal.aborted
)

const cancelDbKeyAcquisition = () => {
  if (!dbKeyRequestController && !isGettingDbKey.value) return

  dbKeyRequestRevision += 1
  const controller = dbKeyRequestController
  dbKeyRequestController = null
  controller?.abort()
  isGettingDbKey.value = false
}

const showDbKeyPersistenceWarning = (result) => {
  if (result?.failure_count > 0 && result?.success_count > 0) {
    warning.value = `解密部分成功：${result.success_count}/${result.total_databases} 个数据库可用；失败文件请查看解密详情，已成功的数据可继续使用。`
  }
  const repaired = Object.values(result?.account_results || {}).flatMap(account =>
    Object.values(account.db_diagnostics || {}).filter(db => db.success && db.index_repair?.success).map(db => db.db_name)
  )
  if (repaired.length) warning.value = [warning.value, `已在解密输出副本中重建索引并通过完整性检查：${repaired.join('、')}。`].filter(Boolean).join(' ')
  if (result?.db_key_persisted !== false) return
  warning.value = [warning.value, DB_KEY_PERSISTENCE_WARNING].filter(Boolean).join(" ")
  logDecryptDebug('decrypt:db-key-persistence-warning', {
    error_count: Array.isArray(result?.db_key_persistence_errors)
      ? result.db_key_persistence_errors.length
      : 0
  })
}

const formatDbKeyError = (err) => {
  const detail = err?.data?.detail ?? err?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    return [detail.code, detail.message || detail.detail].filter(Boolean).join(': ') || JSON.stringify(detail)
  }
  return err?.message || String(err)
}

const loadPlatformCapabilities = async () => {
  platformCapabilitiesLoaded.value = false
  try {
    const capabilities = await getPlatformCapabilities()
    if (!capabilities || !String(capabilities.platform || '').trim()) {
      throw new Error('后端未返回有效的平台能力信息')
    }
    platformCapabilities.value = capabilities
    if (error.value === platformCapabilitiesError.value) error.value = ''
    platformCapabilitiesError.value = ''
    return true
  } catch (err) {
    platformCapabilities.value = { platform: '' }
    platformCapabilitiesError.value = '读取平台能力失败: ' + formatDbKeyError(err)
    error.value = platformCapabilitiesError.value
    return false
  } finally {
    platformCapabilitiesLoaded.value = true
  }
}

const handleGetDbKey = async () => {
  if (isGettingDbKey.value || !platformCapabilitiesLoaded.value) return
  if (platformCapabilitiesError.value && !(await loadPlatformCapabilities())) return

  const dbStoragePath = String(formData.db_storage_path || '').trim()
  formErrors.db_storage_path = ''
  if (
    !/^(?:[a-z]:[\\/]|\\\\|\/)/i.test(dbStoragePath)
    || !/[/\\]db_storage[\\/]*$/i.test(dbStoragePath)
  ) {
    formErrors.db_storage_path = '请填写当前账号 db_storage 目录的绝对路径后再扫描密钥'
    return
  }

  const shouldContinue = await requestGuideDialog({
    eyebrow: '密钥获取提示',
    title: '获取前请确认微信已登录',
    description: '系统会先尝试从当前运行的微信中扫描数据库密钥。这里只做操作提醒，不会强制检查登录状态。',
    details: [
      '保持电脑版微信运行，并登录需要解密的账号',
      '确认下方数据库路径属于同一个微信账号',
      '获取期间不要退出微信或切换到其他账号'
    ],
    note: '离线模式使用纯源码扫描，并用所填目录中的数据库验证候选密钥。扫描失败会直接显示原因。',
    primaryLabel: '准备好了，开始获取',
    secondaryLabel: '暂不获取',
    tone: 'guide'
  })
  if (!shouldContinue) return

  const requestRevision = ++dbKeyRequestRevision
  const requestController = new AbortController()
  dbKeyRequestController = requestController
  isGettingDbKey.value = true

  error.value = ''
  warning.value = ''
  formErrors.key = ''

  try {
    const wechatInstallPath = normalizeWechatInstallPath(formData.wechat_install_path || readStoredWechatInstallPath())
    formData.wechat_install_path = wechatInstallPath
    if (!isDbKeyRequestActive(requestRevision, requestController)) return

    const applySuccessResult = (res) => {
      if (!isDbKeyRequestActive(requestRevision, requestController)) return
      let successMessage = ''
      if (res.data?.method === 'pure_memory') {
        successMessage = '数据库解密密钥已通过纯源码内存扫描获取，并通过数据库验证！'
      } else {
        throw new Error(`后端返回了无法识别的密钥获取方法：${String(res.data?.method)}`)
      }
      if (!/^[0-9a-f]{64}$/i.test(res.data?.db_key || '')) throw new Error('后端成功响应未包含有效的64位数据库密钥')
      formData.key = res.data.db_key
      warning.value = successMessage
      setTimeout(() => {
        if (requestRevision === dbKeyRequestRevision && warning.value === successMessage) warning.value = ''
      }, 3000)
    }

    warning.value = '正在使用纯源码内存扫描获取数据库密钥，并验证候选密钥。'
    const res = await getKeys({
      wechat_install_path: wechatInstallPath,
      db_storage_path: dbStoragePath,
      key_mode: 'pure_memory',
      signal: requestController.signal
    })
    if (!isDbKeyRequestActive(requestRevision, requestController)) return

    if (res && res.status === 0) {
      applySuccessResult(res)
    } else {
      error.value = '获取失败: ' + (res?.errmsg || '未知错误')
      warning.value = ''
    }
  } catch (e) {
    if (!isDbKeyRequestActive(requestRevision, requestController) || e?.name === 'AbortError') return
    error.value = '获取数据库密钥失败: ' + formatDbKeyError(e)
    warning.value = ''
  } finally {
    if (isDbKeyRequestActive(requestRevision, requestController)) {
      dbKeyRequestController = null
      isGettingDbKey.value = false
    }
  }
}

const applyManualKeys = () => {
  manualKeyErrors.xor_key = ''
  manualKeyErrors.aes_key = ''
  error.value = ''
  warning.value = ''

  const aes = normalizeAesKey(manualKeys.aes_key)
  if (!aes.ok) {
    manualKeyErrors.aes_key = aes.message
    return false
  }

  mediaKeys.aes_key = aes.value

  const rawXor = String(manualKeys.xor_key || '').trim()
  if (!rawXor) {
    mediaKeys.xor_key = ''
    return true
  }

  const xor = normalizeXorKey(rawXor)
  if (!xor.ok) {
    manualKeyErrors.xor_key = xor.message
    return false
  }
  mediaKeys.xor_key = xor.value
  return true
}

const clearManualKeys = () => {
  invalidateImageKeyRequests()
  logDecryptDebug('keys:clear')
  manualKeys.xor_key = ''
  manualKeys.aes_key = ''
  imageKeysVerified.value = false
  imageKeyInputOrigin.value = 'empty'
  imageMemoryScanState.value = 'idle'
  imageMemoryScanMessage.value = ''
  manualKeyErrors.xor_key = ''
  manualKeyErrors.aes_key = ''
  mediaKeys.xor_key = ''
  mediaKeys.aes_key = ''
  activeKeyAccount.value = ''
}

// 图片解密相关
const mediaDecryptResult = ref(null)
const mediaDecrypting = ref(false)
const mediaDecryptConcurrency = ref(10)
const emojiDownloadResult = ref(null)
const emojiDownloading = ref(false)
const emojiDownloadConcurrency = ref(20)

// 数据库解密进度（SSE）
const dbDecryptProgress = reactive({
  current: 0,
  total: 0,
  success_count: 0,
  fail_count: 0,
  current_file: '',
  status: '',
  message: ''
})

const dbProgressPercent = computed(() => {
  if (dbDecryptProgress.total === 0) return 0
  return Math.round((dbDecryptProgress.current / dbDecryptProgress.total) * 100)
})

// 实时解密进度
const decryptProgress = reactive({
  current: 0,
  total: 0,
  concurrency: 0,
  success_count: 0,
  skip_count: 0,
  fail_count: 0,
  current_file: '',
  fileStatus: '',
  status: '',
  message: ''
})

// 进度百分比
const progressPercent = computed(() => {
  if (decryptProgress.total === 0) return 0
  return Math.round((decryptProgress.current / decryptProgress.total) * 100)
})

const emojiDownloadProgress = reactive({
  current: 0,
  total: 0,
  concurrency: 0,
  success_count: 0,
  skip_count: 0,
  fail_count: 0,
  current_file: '',
  fileStatus: '',
  status: '',
  message: ''
})

const emojiProgressPercent = computed(() => {
  if (emojiDownloadProgress.total === 0) return 0
  return Math.round((emojiDownloadProgress.current / emojiDownloadProgress.total) * 100)
})

const getEmojiDownloadConcurrency = () => {
  const raw = Number.parseInt(String(emojiDownloadConcurrency.value || 20), 10)
  if (!Number.isFinite(raw)) return 20
  return Math.max(1, Math.min(100, raw))
}

const getMediaDecryptConcurrency = () => {
  const raw = Number.parseInt(String(mediaDecryptConcurrency.value || 10), 10)
  if (!Number.isFinite(raw)) return 10
  return Math.max(1, Math.min(64, raw))
}

// 解密结果存储
const decryptResult = ref(null)
const databaseFailures = computed(() => Object.entries(decryptResult.value?.account_results || {}).flatMap(([account, result]) =>
  Object.entries(result.db_diagnostics || {}).filter(([, db]) => db.success === false).map(([name, db]) => ({
    id: `${account}/${name}`, name, authenticated: db.key_authenticated === true,
    error: db.error === 'key_mismatch' ? '密钥与此数据库不匹配' : (db.error || '数据库完整性检查未通过')
  }))
))

// 验证表单
const validateForm = () => {
  let isValid = true
  formErrors.key = ''
  formErrors.db_storage_path = ''
  
  // 验证密钥
  if (!formData.key) {
    formErrors.key = '请输入解密密钥'
    isValid = false
  } else if (formData.key.length !== 64) {
    formErrors.key = '密钥必须是64位十六进制字符串'
    isValid = false
  } else if (!/^[0-9a-fA-F]+$/.test(formData.key)) {
    formErrors.key = '密钥必须是有效的十六进制字符串'
    isValid = false
  }
  if (formErrors.key) manualDbKey.value.open = true
  
  // 验证路径
  if (!formData.db_storage_path) {
    formErrors.db_storage_path = '请输入数据库存储路径'
    isValid = false
  }
  
  return isValid
}

let dbDecryptEventSource = null
let mediaDecryptEventSource = null
let emojiDownloadEventSource = null

const closeDbDecryptEventSource = () => {
  try {
    if (dbDecryptEventSource) dbDecryptEventSource.close()
  } catch (e) {
    // ignore
  } finally {
    dbDecryptEventSource = null
  }
}

const closeMediaDecryptEventSource = () => {
  try {
    if (mediaDecryptEventSource) mediaDecryptEventSource.close()
  } catch (e) {
    // ignore
  } finally {
    mediaDecryptEventSource = null
  }
}

const closeEmojiDownloadEventSource = () => {
  try {
    if (emojiDownloadEventSource) emojiDownloadEventSource.close()
  } catch (e) {
    // ignore
  } finally {
    emojiDownloadEventSource = null
  }
}

onBeforeUnmount(() => {
  voiceOnboardingDisposed = true
  voiceOnboardingLifecycleEpoch += 1
  voiceOnboardingRefreshRevision += 1
  const activeVoiceModelIds = new Set([
    ...voiceOnboardingModels.value.map((model) => String(model?.id || '').trim()),
    ...voiceModelDownloadStartPromises.keys(),
  ])
  activeVoiceModelIds.forEach((modelId) => {
    invalidateVoiceModelDownload(modelId)
    invalidateVoiceModelObservation(modelId)
  })
  settleGuideDialog(false)
  cancelDbKeyAcquisition()
  ensureKeysRevision += 1
  invalidateImageKeyRequests()
  closeDbDecryptEventSource()
  closeMediaDecryptEventSource()
  closeEmojiDownloadEventSource()
  clearVoiceModelPoll()
  clearVoiceBatchPoll()
})

const resetDbDecryptProgress = () => {
  dbDecryptProgress.current = 0
  dbDecryptProgress.total = 0
  dbDecryptProgress.success_count = 0
  dbDecryptProgress.fail_count = 0
  dbDecryptProgress.current_file = ''
  dbDecryptProgress.status = ''
  dbDecryptProgress.message = ''
}

const resetMediaDecryptProgress = () => {
  decryptProgress.current = 0
  decryptProgress.total = 0
  decryptProgress.concurrency = 0
  decryptProgress.success_count = 0
  decryptProgress.skip_count = 0
  decryptProgress.fail_count = 0
  decryptProgress.current_file = ''
  decryptProgress.fileStatus = ''
  decryptProgress.status = ''
  decryptProgress.message = ''
}

const resetEmojiDownloadProgress = () => {
  emojiDownloadProgress.current = 0
  emojiDownloadProgress.total = 0
  emojiDownloadProgress.concurrency = 0
  emojiDownloadProgress.success_count = 0
  emojiDownloadProgress.skip_count = 0
  emojiDownloadProgress.fail_count = 0
  emojiDownloadProgress.current_file = ''
  emojiDownloadProgress.fileStatus = ''
  emojiDownloadProgress.status = ''
  emojiDownloadProgress.message = ''
}

// 处理解密
const handleDecrypt = async () => {
  if (!validateForm()) {
    return
  }

  logDecryptDebug('decrypt:start')
  loading.value = true
  decryptResult.value = null
  error.value = ''
  warning.value = ''

  resetDbDecryptProgress()
  resetMediaDecryptProgress()
  resetEmojiDownloadProgress()
  mediaDecryptResult.value = null
  emojiDownloadResult.value = null
  mediaDecrypting.value = false
  emojiDownloading.value = false
  closeMediaDecryptEventSource()
  closeEmojiDownloadEventSource()

  try {
    const canSse = process.client && typeof window !== 'undefined' && typeof EventSource !== 'undefined'

    // Fallback: 如果环境不支持 SSE，则使用普通 POST（无进度）。
    if (!canSse) {
      const result = await decryptDatabase({
        key: formData.key,
        db_storage_path: formData.db_storage_path
      })

      if (result.status === 'completed') {
        decryptResult.value = result
        if (process.client && typeof window !== 'undefined') {
          sessionStorage.setItem('decryptResult', JSON.stringify(result))
        }
        const accounts = Object.keys(result.account_results || {})
        if (accounts.length > 0) {
          mediaAccount.value = accounts[0]
        } else {
          const match = String(formData.db_storage_path || '').match(/(wxid_[a-zA-Z0-9]+)/)
          if (match) mediaAccount.value = match[1]
        }
        logDecryptDebug('decrypt:completed-fallback')

        currentStep.value = 1
        await ensureKeysForAccount(mediaAccount.value)
        showDbKeyPersistenceWarning(result)

      } else if (result.status === 'failed') {
        if (result.failure_count > 0 && result.success_count === 0) {
          error.value = result.message || '所有文件解密失败'
        } else {
          error.value = '部分文件解密失败，请检查密钥是否正确'
        }
      } else {
        error.value = result.message || '解密失败，请检查输入信息'
      }

      loading.value = false
      return
    }

    // SSE: 解密过程实时推送进度
    if (dbDecryptEventSource) {
      try {
        dbDecryptEventSource.close()
      } catch (e) {}
      dbDecryptEventSource = null
    }

    const params = new URLSearchParams()
    params.set('key', formData.key)
    params.set('db_storage_path', formData.db_storage_path)
    const apiBase = useApiBase()
    const url = `${apiBase}/decrypt_stream?${params.toString()}`

    dbDecryptProgress.message = '连接中...'
    const eventSource = new EventSource(url)
    dbDecryptEventSource = eventSource

    eventSource.onmessage = async (event) => {
      if (dbDecryptEventSource !== eventSource) return

      try {
        const data = JSON.parse(event.data)

        if (data.type === 'scanning') {
          dbDecryptProgress.message = data.message || '正在扫描数据库文件...'
        } else if (data.type === 'start') {
          dbDecryptProgress.total = data.total || 0
          dbDecryptProgress.message = data.message || '开始解密...'
        } else if (data.type === 'progress') {
          dbDecryptProgress.current = data.current || 0
          dbDecryptProgress.total = data.total || 0
          dbDecryptProgress.success_count = data.success_count || 0
          dbDecryptProgress.fail_count = data.fail_count || 0
          dbDecryptProgress.current_file = data.current_file || ''
          dbDecryptProgress.status = data.status || ''
          dbDecryptProgress.message = data.message || ''
        } else if (data.type === 'phase') {
          // e.g. building cache
          dbDecryptProgress.message = data.message || ''
        } else if (data.type === 'complete') {
          dbDecryptProgress.status = 'complete'
          dbDecryptProgress.current = data.total_databases || dbDecryptProgress.total
          dbDecryptProgress.total = data.total_databases || dbDecryptProgress.total
          dbDecryptProgress.success_count = data.success_count || 0
          dbDecryptProgress.fail_count = data.failure_count || 0
          dbDecryptProgress.message = data.message || '解密完成'

          decryptResult.value = data
          if (process.client && typeof window !== 'undefined') {
            sessionStorage.setItem('decryptResult', JSON.stringify(data))
          }

          const accounts = Object.keys(data.account_results || {})
          if (accounts.length > 0) {
            mediaAccount.value = accounts[0]
          } else {
            const match = String(formData.db_storage_path || '').match(/(wxid_[a-zA-Z0-9]+)/)
            if (match) mediaAccount.value = match[1]
          }
          logDecryptDebug('decrypt:completed-sse')

          try {
            eventSource.close()
          } catch (e) {}
          dbDecryptEventSource = null
          loading.value = false

          if (data.status === 'completed') {
            currentStep.value = 1
            await ensureKeysForAccount(mediaAccount.value)
            showDbKeyPersistenceWarning(data)
          } else if (data.status === 'failed') {
            error.value = data.message || '所有文件解密失败'
          } else {
            error.value = data.message || '解密失败，请检查输入信息'
          }
        } else if (data.type === 'error') {
          error.value = data.message || '解密失败，请检查输入信息'
          try {
            eventSource.close()
          } catch (e) {}
          dbDecryptEventSource = null
          loading.value = false
        }
      } catch {
        // JSON exceptions can quote payloads; EventSource errors carry the request URL.
        error.value = '数据库进度消息处理失败，当前进度未知'
        logDecryptDebug('decrypt:stream-message-error')
      }
    }

    eventSource.onerror = () => {
      if (dbDecryptEventSource !== eventSource) return

      logDecryptDebug('decrypt:stream-error')
      try {
        eventSource.close()
      } catch (err) {}
      dbDecryptEventSource = null
      if (loading.value) {
        error.value = 'SSE连接中断，请重试'
        loading.value = false
      }
    }
  } catch (err) {
    error.value = err.message || '解密过程中发生错误'
    loading.value = false
  }
}

// 批量解密所有图片（使用SSE实时进度）
const decryptAllImages = async () => {
  closeMediaDecryptEventSource()
  mediaDecrypting.value = true
  mediaDecryptResult.value = null
  error.value = ''
  warning.value = ''
  const configuredConcurrency = getMediaDecryptConcurrency()
  mediaDecryptConcurrency.value = configuredConcurrency
  logDecryptDebug('media-decrypt:start', { concurrency: configuredConcurrency })
  
  // 重置进度
  resetMediaDecryptProgress()
  
  try {
    // 构建SSE URL
    const params = new URLSearchParams()
    if (mediaAccount.value) params.set('account', mediaAccount.value)
    if (mediaKeys.xor_key) params.set('xor_key', mediaKeys.xor_key)
    if (mediaKeys.aes_key) params.set('aes_key', mediaKeys.aes_key)
    params.set('concurrency', String(configuredConcurrency))
    const apiBase = useApiBase()
    const url = `${apiBase}/media/decrypt_all_stream?${params.toString()}`
    
    // 使用EventSource接收SSE
    const eventSource = new EventSource(url)
    mediaDecryptEventSource = eventSource
    
    eventSource.onmessage = (event) => {
      if (mediaDecryptEventSource !== eventSource) return

      try {
        const data = JSON.parse(event.data)
        
        if (data.type === 'scanning') {
          decryptProgress.current_file = '正在扫描文件...'
          decryptProgress.message = data.message || '正在扫描图片文件...'
        } else if (data.type === 'start') {
          decryptProgress.total = data.total || 0
          decryptProgress.concurrency = data.concurrency || configuredConcurrency
          decryptProgress.message = data.message || ''
        } else if (data.type === 'progress') {
          decryptProgress.current = data.current || 0
          decryptProgress.total = data.total || 0
          decryptProgress.concurrency = data.concurrency || configuredConcurrency
          decryptProgress.success_count = data.success_count || 0
          decryptProgress.skip_count = data.skip_count || 0
          decryptProgress.fail_count = data.fail_count || 0
          decryptProgress.current_file = data.current_file || ''
          decryptProgress.fileStatus = data.status || ''
          decryptProgress.message = data.message || ''
        } else if (data.type === 'complete') {
          decryptProgress.status = 'complete'
          decryptProgress.current = data.total || 0
          decryptProgress.total = data.total || 0
          decryptProgress.concurrency = data.concurrency || configuredConcurrency
          decryptProgress.success_count = data.success_count || 0
          decryptProgress.skip_count = data.skip_count || 0
          decryptProgress.fail_count = data.fail_count || 0
          decryptProgress.message = data.message || '解密完成'
          mediaDecryptResult.value = data
          mediaDecrypting.value = false
          logDecryptDebug('media-decrypt:complete', {
            total: data.total,
            concurrency: data.concurrency,
            success_count: data.success_count,
            skip_count: data.skip_count,
            fail_count: data.fail_count
          })
          closeMediaDecryptEventSource()
        } else if (data.type === 'error') {
          error.value = data.message
          logDecryptDebug('media-decrypt:error-event')
          mediaDecrypting.value = false
          closeMediaDecryptEventSource()
        }
      } catch {
        error.value = '图片进度消息处理失败，当前进度未知'
        logDecryptDebug('media-decrypt:stream-message-error')
      }
    }
    
    eventSource.onerror = () => {
      if (mediaDecryptEventSource !== eventSource) return

      logDecryptDebug('media-decrypt:stream-error')
      closeMediaDecryptEventSource()
      if (mediaDecrypting.value) {
        error.value = 'SSE连接中断，请重试'
        mediaDecrypting.value = false
      }
    }
  } catch (err) {
    error.value = err.message || '图片解密过程中发生错误'
    mediaDecrypting.value = false
    closeMediaDecryptEventSource()
  }
}

const cancelMediaDecrypt = () => {
  if (!mediaDecrypting.value) return

  decryptProgress.status = 'cancelled'
  decryptProgress.message = '已停止图片解密'
  mediaDecrypting.value = false
  warning.value = '已停止图片解密，已完成的图片会保留。'
  logDecryptDebug('media-decrypt:cancelled', {
    current: decryptProgress.current,
    total: decryptProgress.total,
    concurrency: decryptProgress.concurrency || getMediaDecryptConcurrency()
  })
  closeMediaDecryptEventSource()
}

const downloadAllEmojis = async () => {
  closeEmojiDownloadEventSource()
  emojiDownloading.value = true
  emojiDownloadResult.value = null
  error.value = ''
  warning.value = ''
  const configuredConcurrency = getEmojiDownloadConcurrency()
  emojiDownloadConcurrency.value = configuredConcurrency
  logDecryptDebug('emoji-download:start', { concurrency: configuredConcurrency })

  resetEmojiDownloadProgress()

  try {
    const params = new URLSearchParams()
    if (mediaAccount.value) params.set('account', mediaAccount.value)
    params.set('concurrency', String(configuredConcurrency))
    const apiBase = useApiBase()
    const url = `${apiBase}/media/emoji/download_all_stream?${params.toString()}`

    const eventSource = new EventSource(url)
    emojiDownloadEventSource = eventSource

    eventSource.onmessage = (event) => {
      if (emojiDownloadEventSource !== eventSource) return

      try {
        const data = JSON.parse(event.data)

        if (data.type === 'scanning') {
          emojiDownloadProgress.current_file = '正在扫描表情资源...'
          emojiDownloadProgress.message = data.message || '正在扫描表情资源...'
        } else if (data.type === 'start') {
          emojiDownloadProgress.total = data.total || 0
          emojiDownloadProgress.concurrency = data.concurrency || configuredConcurrency
          emojiDownloadProgress.message = data.message || ''
        } else if (data.type === 'progress') {
          emojiDownloadProgress.current = data.current || 0
          emojiDownloadProgress.total = data.total || 0
          emojiDownloadProgress.concurrency = data.concurrency || configuredConcurrency
          emojiDownloadProgress.success_count = data.success_count || 0
          emojiDownloadProgress.skip_count = data.skip_count || 0
          emojiDownloadProgress.fail_count = data.fail_count || 0
          emojiDownloadProgress.current_file = data.current_file || ''
          emojiDownloadProgress.fileStatus = data.status || ''
          emojiDownloadProgress.message = data.message || ''
        } else if (data.type === 'complete') {
          emojiDownloadProgress.status = 'complete'
          emojiDownloadProgress.current = data.total || 0
          emojiDownloadProgress.total = data.total || 0
          emojiDownloadProgress.concurrency = data.concurrency || configuredConcurrency
          emojiDownloadProgress.success_count = data.success_count || 0
          emojiDownloadProgress.skip_count = data.skip_count || 0
          emojiDownloadProgress.fail_count = data.fail_count || 0
          emojiDownloadProgress.message = data.message || '表情下载完成'
          emojiDownloadResult.value = data
          emojiDownloading.value = false
          logDecryptDebug('emoji-download:complete', {
            total: data.total,
            concurrency: data.concurrency,
            success_count: data.success_count,
            skip_count: data.skip_count,
            fail_count: data.fail_count
          })
          closeEmojiDownloadEventSource()
        } else if (data.type === 'error') {
          error.value = data.message || '表情下载失败'
          logDecryptDebug('emoji-download:error-event')
          emojiDownloading.value = false
          closeEmojiDownloadEventSource()
        }
      } catch {
        error.value = '表情下载进度消息处理失败，当前进度未知'
        logDecryptDebug('emoji-download:stream-message-error')
      }
    }

    eventSource.onerror = () => {
      if (emojiDownloadEventSource !== eventSource) return

      logDecryptDebug('emoji-download:stream-error')
      closeEmojiDownloadEventSource()
      if (emojiDownloading.value) {
        error.value = '表情下载连接中断，请重试'
        emojiDownloading.value = false
      }
    }
  } catch (err) {
    error.value = err.message || '表情下载过程中发生错误'
    emojiDownloading.value = false
    closeEmojiDownloadEventSource()
  }
}

const cancelEmojiDownload = () => {
  if (!emojiDownloading.value) return

  emojiDownloadProgress.status = 'cancelled'
  emojiDownloading.value = false
  warning.value = '已停止表情下载，已完成的表情会保留。'
  logDecryptDebug('emoji-download:cancelled', {
    current: emojiDownloadProgress.current,
    total: emojiDownloadProgress.total
  })
  closeEmojiDownloadEventSource()
}

const clearVoiceModelPoll = () => {
  if (voiceModelPollTimer) clearTimeout(voiceModelPollTimer)
  voiceModelPollTimer = null
}

function scheduleVoiceModelPoll() {
  if (voiceOnboardingDisposed || voiceModelPollTimer || currentStep.value !== 4) return
  const model = voiceOnboardingModels.value.find((item) => (
    isVoiceModelDownloading(item)
    && item.downloadJobId
    && !isVoiceModelDeletePending(item.id)
  ))
  if (!model) return
  const generation = voiceModelDownloadGeneration(model.id)
  const lifecycleEpoch = voiceOnboardingLifecycleEpoch
  voiceModelPollTimer = setTimeout(() => {
    voiceModelPollTimer = null
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    void pollVoiceModelDownload(model, generation, lifecycleEpoch)
  }, 1000)
}

const clearVoiceBatchPoll = () => {
  if (voiceBatchPollTimer) clearTimeout(voiceBatchPollTimer)
  voiceBatchPollTimer = null
}

const pollVoiceOnboardingBatch = async (jobId, lifecycleEpoch = voiceOnboardingLifecycleEpoch) => {
  clearVoiceBatchPoll()
  if (!jobId || !isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
  try {
    const job = await getVoiceTranscriptionBatch(jobId)
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    applyVoiceOnboardingBatch(job)
    if (['queued', 'running'].includes(String(job?.status || ''))) {
      voiceBatchPollTimer = setTimeout(() => pollVoiceOnboardingBatch(jobId, lifecycleEpoch), 1000)
    }
  } catch (e) {
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    voiceOnboardingError.value = String(e?.message || '读取语音转换进度失败')
  }
}

const refreshVoiceOnboarding = async ({ preserveError = false } = {}) => {
  const lifecycleEpoch = voiceOnboardingLifecycleEpoch
  if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
  const refreshRevision = ++voiceOnboardingRefreshRevision
  clearVoiceModelPoll()
  const observationEpochs = beginVoiceModelRefreshObservations()
  voiceOnboardingLoading.value = true
  if (!preserveError) voiceOnboardingError.value = ''
  try {
    const [status, batch] = await Promise.all([
      getVoiceTranscriptionStatus(),
      getLatestVoiceTranscriptionBatch(mediaAccount.value || ''),
    ])
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch) || refreshRevision !== voiceOnboardingRefreshRevision) return
    applyVoiceOnboardingStatus(status, { observationEpochs })
    applyVoiceOnboardingBatch(batch)
    if (['queued', 'running'].includes(String(batch?.status || '')) && batch?.jobId) {
      void pollVoiceOnboardingBatch(batch.jobId, lifecycleEpoch)
    }
  } catch (e) {
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch) || refreshRevision !== voiceOnboardingRefreshRevision) return
    voiceOnboardingError.value = String(e?.message || '读取语音转文字状态失败')
  } finally {
    if (isVoiceOnboardingLifecycleActive(lifecycleEpoch) && refreshRevision === voiceOnboardingRefreshRevision) {
      voiceOnboardingLoading.value = false
    }
  }
}

const setVoiceOnboardingDevice = async (device) => {
  const lifecycleEpoch = voiceOnboardingLifecycleEpoch
  const next = String(device || '').trim().toLowerCase()
  if (
    !isVoiceOnboardingLifecycleActive(lifecycleEpoch)
    || !['cpu', 'cuda'].includes(next)
    || next === voiceOnboardingRequestedDevice.value
    || (next === 'cuda' && !voiceOnboardingCudaAvailable.value)
    || voiceOnboardingDeviceBusy.value
    || voiceOnboardingLoading.value
    || voiceBatchRunning.value
    || voiceModelBusy.value
    || voiceOnboardingDeviceLocked.value
  ) return

  voiceOnboardingDeviceBusy.value = true
  voiceOnboardingError.value = ''
  try {
    const response = await setVoiceTranscriptionDevice(next)
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    applyVoiceOnboardingStatus(response?.configuration || response)
  } catch (e) {
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    voiceOnboardingError.value = String(e?.message || '设置语音转文字推理设备失败')
  } finally {
    if (isVoiceOnboardingLifecycleActive(lifecycleEpoch)) voiceOnboardingDeviceBusy.value = false
  }
}

const pollVoiceModelDownload = async (
  model,
  generation = voiceModelDownloadGeneration(model?.id),
  lifecycleEpoch = voiceOnboardingLifecycleEpoch,
) => {
  if (!model?.id || !model.downloadJobId || !isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
  if (generation !== voiceModelDownloadGeneration(model.id) || isVoiceModelDeletePending(model.id)) return
  const observationEpoch = invalidateVoiceModelObservation(model.id)
  try {
    const job = await getVoiceTranscriptionModelDownload(model.downloadJobId)
    if (
      !isVoiceOnboardingLifecycleActive(lifecycleEpoch)
      || generation !== voiceModelDownloadGeneration(model.id)
      || observationEpoch !== voiceModelObservationEpoch(model.id)
      || isVoiceModelDeletePending(model.id)
    ) return
    updateVoiceOnboardingModelDownload(model.id, job)
    if (['queued', 'running'].includes(String(job?.status || ''))) {
      voiceOnboardingError.value = ''
      scheduleVoiceModelPoll()
      return
    }
    const downloadError = job?.status === 'error'
      ? String(job?.error || '模型下载失败')
      : ''
    if (downloadError) voiceOnboardingError.value = downloadError
    await refreshVoiceOnboarding({ preserveError: !!downloadError })
  } catch (e) {
    if (
      !isVoiceOnboardingLifecycleActive(lifecycleEpoch)
      || generation !== voiceModelDownloadGeneration(model.id)
      || observationEpoch !== voiceModelObservationEpoch(model.id)
      || isVoiceModelDeletePending(model.id)
    ) return
    voiceOnboardingError.value = String(e?.message || '模型下载状态读取失败')
    await refreshVoiceOnboarding({ preserveError: true })
    scheduleVoiceModelPoll()
  }
}

const prepareVoiceOnboardingModel = async (model) => {
  const lifecycleEpoch = voiceOnboardingLifecycleEpoch
  if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch) || voiceOnboardingModelDisabled(model)) return
  const generation = voiceModelDownloadGeneration(model.id)
  const actionType = model.downloaded ? 'select' : 'download'
  voiceModelAction.value = { id: model.id, type: actionType }
  voiceOnboardingError.value = ''
  voiceOnboardingMessage.value = ''
  let startRequest = null
  try {
    if (!model.selected) {
      const response = await setVoiceTranscriptionModel(model.id)
      if (
        !isVoiceOnboardingLifecycleActive(lifecycleEpoch)
        || generation !== voiceModelDownloadGeneration(model.id)
        || isVoiceModelDeletePending(model.id)
      ) return
      voiceOnboardingRefreshRevision += 1
      voiceOnboardingLoading.value = false
      invalidateVoiceModelObservation(model.id)
      applyVoiceOnboardingStatus(response?.configuration || response)
    }
    if (model.downloaded) {
      await refreshVoiceOnboarding()
      return
    }
    startRequest = downloadVoiceTranscriptionModel(model.id)
    voiceModelDownloadStartPromises.set(model.id, startRequest)
    const job = await startRequest
    if (
      !isVoiceOnboardingLifecycleActive(lifecycleEpoch)
      || generation !== voiceModelDownloadGeneration(model.id)
      || isVoiceModelDeletePending(model.id)
    ) return
    voiceOnboardingRefreshRevision += 1
    voiceOnboardingLoading.value = false
    invalidateVoiceModelObservation(model.id)
    updateVoiceOnboardingModelDownload(model.id, job)
    voiceOnboardingMessage.value = `${model.name} 已加入下载队列。`
    scheduleVoiceModelPoll()
  } catch (e) {
    if (
      !isVoiceOnboardingLifecycleActive(lifecycleEpoch)
      || generation !== voiceModelDownloadGeneration(model.id)
      || isVoiceModelDeletePending(model.id)
    ) return
    voiceOnboardingError.value = String(e?.message || '模型准备失败')
  } finally {
    if (startRequest && voiceModelDownloadStartPromises.get(model.id) === startRequest) {
      voiceModelDownloadStartPromises.delete(model.id)
    }
    if (isVoiceOnboardingLifecycleActive(lifecycleEpoch) && isVoiceModelActionBusy(model.id, actionType)) {
      voiceModelAction.value = { id: '', type: '' }
    }
  }
}

let confirmingVoiceModelDelete = false

const removeVoiceOnboardingModel = async (model) => {
  const lifecycleEpoch = voiceOnboardingLifecycleEpoch
  if (
    confirmingVoiceModelDelete
    || !isVoiceOnboardingLifecycleActive(lifecycleEpoch)
    || !canDeleteVoiceOnboardingModel(model)
    || isVoiceModelDeleting(model)
  ) return
  const stoppingDownload = isVoiceModelDownloading(model) || isVoiceModelActionBusy(model.id, 'download')
  const message = stoppingDownload
    ? `确定停止 ${model.name} 模型的下载并删除已下载的临时文件吗？`
    : `确定删除本机上的 ${model.name} 模型吗？需要时可重新下载。`
  confirmingVoiceModelDelete = true
  let confirmed = false
  try {
    confirmed = await appConfirm(message, { danger: true })
  } finally {
    confirmingVoiceModelDelete = false
  }
  if (!confirmed) return
  if (
    !isVoiceOnboardingLifecycleActive(lifecycleEpoch)
    || !canDeleteVoiceOnboardingModel(model)
    || isVoiceModelDeleting(model)
  ) return

  voiceOnboardingRefreshRevision += 1
  invalidateVoiceModelDownload(model.id)
  invalidateVoiceModelObservation(model.id)
  setVoiceModelDeletePending(model.id, true)
  voiceModelAction.value = { id: model.id, type: 'delete' }
  voiceOnboardingError.value = ''
  voiceOnboardingMessage.value = ''
  clearVoiceModelPoll()
  clearVoiceOnboardingModelDownloadState(model.id)
  try {
    const pendingStart = voiceModelDownloadStartPromises.get(model.id)
    if (pendingStart) {
      try {
        await pendingStart
      } catch {}
    }
    const result = await deleteVoiceTranscriptionModel(model.id)
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    await refreshVoiceOnboarding()
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    const freedBytes = normalizeVoiceModelDownloadBytes(result?.freedBytes)
    voiceOnboardingMessage.value = freedBytes > 0
      ? `已删除 ${model.name}，释放 ${formatVoiceModelBytes(freedBytes)}。`
      : `${model.name} 的本地缓存已清理。`
  } catch (e) {
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    setVoiceModelDeletePending(model.id, false)
    await refreshVoiceOnboarding({ preserveError: true })
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    voiceOnboardingError.value = String(e?.message || `删除 ${model.name} 失败`)
  } finally {
    if (isVoiceOnboardingLifecycleActive(lifecycleEpoch)) {
      setVoiceModelDeletePending(model.id, false)
      if (isVoiceModelActionBusy(model.id, 'delete')) voiceModelAction.value = { id: '', type: '' }
      scheduleVoiceModelPoll()
    }
  }
}

const startVoiceOnboardingBatch = async () => {
  const lifecycleEpoch = voiceOnboardingLifecycleEpoch
  if (
    !isVoiceOnboardingLifecycleActive(lifecycleEpoch)
    || !voiceOnboardingStatus.value?.available
    || voiceBatchRunning.value
    || voiceOnboardingDeviceBusy.value
    || !commitVoiceBatchConcurrency()
  ) return
  voiceOnboardingError.value = ''
  try {
    const job = await startVoiceTranscriptionBatch({
      account: mediaAccount.value || null,
      force: false,
      concurrency: voiceBatchConcurrency.value,
    })
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    applyVoiceOnboardingBatch(job)
    void pollVoiceOnboardingBatch(job?.jobId, lifecycleEpoch)
  } catch (e) {
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    voiceOnboardingError.value = String(e?.message || '启动批量语音转换失败')
  }
}

const cancelVoiceOnboardingBatch = async () => {
  const lifecycleEpoch = voiceOnboardingLifecycleEpoch
  const jobId = String(voiceOnboardingBatch.value?.jobId || '')
  if (!jobId || !isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
  try {
    await cancelVoiceTranscriptionBatch(jobId)
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    await pollVoiceOnboardingBatch(jobId, lifecycleEpoch)
  } catch (e) {
    if (!isVoiceOnboardingLifecycleActive(lifecycleEpoch)) return
    voiceOnboardingError.value = String(e?.message || '停止语音转换失败')
  }
}

const goToVoiceTranscriptionStep = async () => {
  if (emojiDownloading.value) return
  error.value = ''
  warning.value = ''
  currentStep.value = 4
  await refreshVoiceOnboarding()
}

const cancelDatabaseDecrypt = () => {
  if (!loading.value) return

  closeDbDecryptEventSource()
  loading.value = false
  dbDecryptProgress.status = 'cancelled'
  dbDecryptProgress.message = '已停止数据库解密'
  logDecryptDebug('decrypt:cancelled-by-back', {
    current: dbDecryptProgress.current,
    total: dbDecryptProgress.total
  })
}

const confirmBackFromRunningStep = () => {
  const runningStep = currentStep.value === 0 && loading.value
    ? { title: '数据库仍在解密', description: '返回账号选择会停止接收当前解密进度，已经生成的文件会保留。' }
    : currentStep.value === 0 && isGettingDbKey.value
      ? {
          title: '数据库密钥仍在获取',
          description: '返回账号选择会停止当前页面等待密钥扫描结果。',
          details: ['页面将不再接收本次密钥结果', '已经启动的内存扫描可能仍在后台运行']
        }
    : currentStep.value === 2 && mediaDecrypting.value
      ? { title: '图片仍在解密', description: '返回填写图片密钥会停止当前图片解密，已经完成的图片会保留。' }
      : currentStep.value === 3 && emojiDownloading.value
        ? { title: '表情仍在下载', description: '返回图片解密会停止当前下载，已经完成的表情会保留。' }
        : currentStep.value === 4 && voiceBatchRunning.value
          ? { title: '语音仍在转换', description: '返回表情下载会停止当前批量转换，已经完成的文字会保留。' }
        : null

  if (!runningStep) return Promise.resolve(true)
  return requestGuideDialog({
    eyebrow: '确认回退',
    title: runningStep.title,
    description: runningStep.description,
    details: runningStep.details || ['当前任务不会在后台继续显示进度', '稍后可以回到此步骤重新开始'],
    note: '取消后会留在当前步骤，任务继续运行。',
    primaryLabel: '停止并返回',
    secondaryLabel: '继续当前任务',
    tone: 'warning'
  })
}

const goBackFromCurrentStep = async () => {
  const fromStep = currentStep.value
  if (!(await confirmBackFromRunningStep())) return

  if (fromStep === 0) {
    cancelDatabaseDecrypt()
    cancelDbKeyAcquisition()
    error.value = ''
    warning.value = ''
    await navigateTo('/detection-result')
    return
  }

  if (fromStep === 1) {
    ensureKeysRevision += 1
    invalidateImageKeyRequests()
  }
  if (fromStep === 2) cancelMediaDecrypt()
  if (fromStep === 3) cancelEmojiDownload()
  if (fromStep === 4 && voiceBatchRunning.value) await cancelVoiceOnboardingBatch()
  if (fromStep === 4) clearVoiceModelPoll()
  error.value = ''
  warning.value = ''
  currentStep.value = Math.max(0, fromStep - 1)
}

const goToEmojiDownloadStep = () => {
  if (mediaDecrypting.value) return

  error.value = ''
  warning.value = ''
  currentStep.value = 3
}

// 从密钥步骤进入图片解密步骤
const goToMediaDecryptStep = async () => {
  if (isImageKeyAcquisitionPending.value) return
  error.value = ''
  warning.value = ''
  // 校验并应用（未填写则允许直接进入，后端会使用已保存密钥或报错提示）
  const ok = applyManualKeys()
  logDecryptDebug('media-step:apply-manual', { ok })
  if (!ok || manualKeyErrors.xor_key || manualKeyErrors.aes_key) return

  if (!mediaKeys.xor_key) {
    const shouldContinue = await requestGuideDialog({
      eyebrow: '图片密钥提示',
      title: '尚未填写图片 XOR 密钥',
      description: '您可以继续进入图片解密步骤，但加密图片、视频缩略图等媒体大概率无法正常显示。',
      details: [
        '纯文本聊天记录不受图片密钥影响',
        '图片解密可能出现大量失败或空白预览',
        '之后仍可返回此流程补充密钥并重新解密'
      ],
      note: '这里只提示可能的影响，不会强制要求填写图片密钥。',
      primaryLabel: '仍然进入图片解密',
      secondaryLabel: '返回填写密钥',
      tone: 'warning'
    })
    if (!shouldContinue) return
  }

  // 用户已输入 XOR 时，自动保存一次，避免下次重复输入（失败不影响继续）
  if (mediaKeys.xor_key && !imageKeysVerified.value) {
    try {
      const aesVal = String(mediaKeys.aes_key || '').trim()
      logDecryptDebug('media-step:save-keys')
      await saveMediaKeys({
        account: mediaAccount.value || null,
        xor_key: mediaKeys.xor_key,
        aes_key: aesVal ? aesVal : null
      })
    } catch (e) {
      logDecryptDebug('media-step:save-keys-error', { status: e?.status })
    }
  } else if (mediaKeys.xor_key) {
    logDecryptDebug('media-step:skip-save-verified')
  }
  currentStep.value = 2
}

// 跳过图片解密，直接查看聊天记录
const skipToChat = async () => {
  if (isImageKeyAcquisitionPending.value) return
  if (!mediaDecryptResult.value) {
    const shouldContinue = await requestGuideDialog({
      eyebrow: '跳过媒体准备',
      title: '确定暂时跳过图片解密？',
      description: '跳过后可以直接查看聊天记录，但尚未解密的图片和其他媒体可能显示为空或加载失败。',
      details: [
        '已解密的文字消息可以正常查看和搜索',
        '未处理的图片、缩略图和部分媒体暂时不可用',
        '之后可以重新进入解密流程继续处理媒体文件'
      ],
      note: '跳过不会删除已完成的数据，也不会修改微信客户端中的内容。',
      primaryLabel: '仍然查看聊天记录',
      secondaryLabel: '继续准备媒体',
      tone: 'warning'
    })
    if (!shouldContinue) return
  }

  try {
    const ok = applyManualKeys()
    if (ok && mediaKeys.xor_key && !imageKeysVerified.value) {
      const aesVal = String(mediaKeys.aes_key || '').trim()
      logDecryptDebug('skip-chat:save-keys')
      await saveMediaKeys({
        account: mediaAccount.value || null,
        xor_key: mediaKeys.xor_key,
        aes_key: aesVal ? aesVal : null
      })
    } else if (ok && mediaKeys.xor_key) {
      logDecryptDebug('skip-chat:skip-save-verified')
    }
  } catch (e) {
    logDecryptDebug('skip-chat:save-keys-error', { status: e?.status })
  }
  navigateTo('/chat')
}

onMounted(async () => {
  if (!process.client || typeof window === 'undefined') return
  formData.wechat_install_path = readStoredWechatInstallPath()
  // Consume this navigation's selection before a slow platform check can see the next one.
  const raw = sessionStorage.getItem('selectedAccount')
  if (raw !== null) {
    sessionStorage.removeItem('selectedAccount')
    try {
      const { data_dir, account_name } = JSON.parse(raw)
      if ((data_dir != null && typeof data_dir !== 'string') ||
          (account_name != null && typeof account_name !== 'string') ||
          (!data_dir?.trim() && !account_name?.trim())) throw new TypeError('Invalid account selection')
      if (data_dir) formData.db_storage_path = data_dir.replace(/[\\/]+$/, '') + '\\db_storage'
      if (account_name) mediaAccount.value = account_name
    } catch {
      // JSON parse errors can contain the private directory.
      error.value = '传入的资料目录或账号格式无效，请重新选择。'
    }
  }
  const revision = ensureKeysRevision
  const selection = { account: currentImageKeyAccount(), dbStoragePath: formData.db_storage_path }
  await loadPlatformCapabilities()
  if (selection.account && revision === ensureKeysRevision && imageKeyContextStillSelected(selection)) {
    await ensureKeysForAccount(selection.account)
  }
})
</script>
