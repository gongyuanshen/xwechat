'use strict';

const bridge = window.xwechatLockSettings;
const form = document.querySelector('#password-form');
const policyForm = document.querySelector('#policy-form');
const switchPolicy = document.querySelector('#switch-policy');
const idleTimeout = document.querySelector('#idle-timeout');
const trayLock = document.querySelector('#tray-lock');
const lockHotkey = document.querySelector('#lock-hotkey');
const actions = document.querySelector('#actions');
const setRecoveryLabel = document.querySelector('#set-recovery-label');

const recoveryQuestionBox = document.querySelector('#recovery-question-box');
const recoveryQuestionLabel = document.querySelector('#recovery-question-label');
const recoveryQuestionText = document.querySelector('#recovery-question-text');
const recoveryAnswerRow = document.querySelector('#recovery-answer-row');
const verifyRecoveryAnswer = document.querySelector('#verify-recovery-answer');

const currentRow = document.querySelector('#current-row');
const current = document.querySelector('#current-password');
const newRows = document.querySelector('#new-rows');
const next = document.querySelector('#new-password');
const confirmation = document.querySelector('#confirm-password');

const recoverySetupRows = document.querySelector('#recovery-setup-rows');
const recoveryQuestionInput = document.querySelector('#recovery-question');
const recoveryAnswerInput = document.querySelector('#recovery-answer');
const confirmRecoveryAnswerInput = document.querySelector('#confirm-recovery-answer');

const toggleChangeMode = document.querySelector('#toggle-change-mode');
const close = document.querySelector('#close');
const submit = document.querySelector('#submit');
const description = document.querySelector('#description');
const message = document.querySelector('#message');
const savedMessage = '自动锁定设置已保存。';

let enabled = false;
let hasRecovery = false;
let recoveryQuestion = '';
let useCurrentPasswordForChange = false;
let hotkeyError = '';

const allSecretInputs = () => [
  verifyRecoveryAnswer,
  current,
  next,
  confirmation,
  recoveryAnswerInput,
  confirmRecoveryAnswerInput,
];

function clearFormInputs({ keepQuestion = false } = {}) {
  for (const field of allSecretInputs()) field.value = '';
  if (!keepQuestion) recoveryQuestionInput.value = '';
}

function selected() {
  return enabled ? form.elements.action.value : 'enable';
}

function effectiveAction() {
  const mode = selected();
  if (mode === 'changePassword' && hasRecovery && !useCurrentPasswordForChange) {
    return 'resetPasswordWithRecovery';
  }
  return mode;
}

function focusPrimaryInput() {
  const action = effectiveAction();
  if (action === 'resetPasswordWithRecovery') verifyRecoveryAnswer.focus();
  else if (action === 'enable') next.focus();
  else current.focus();
}

function updateFields() {
  const mode = selected();
  const action = effectiveAction();

  actions.hidden = !enabled;
  setRecoveryLabel.textContent = hasRecovery ? '修改密保问题' : '设置密保问题';

  const showVerifyQuestion = action === 'resetPasswordWithRecovery';
  const showCurrentQuestionHint = action === 'setRecovery' && hasRecovery;
  recoveryQuestionBox.hidden = !(showVerifyQuestion || showCurrentQuestionHint);
  recoveryQuestionLabel.textContent = showCurrentQuestionHint ? '当前密保问题' : '密保问题';
  recoveryQuestionText.textContent = recoveryQuestion;

  recoveryAnswerRow.hidden = !showVerifyQuestion;
  verifyRecoveryAnswer.required = showVerifyQuestion;

  const needsCurrentPassword = action === 'changePassword' || action === 'setRecovery' || action === 'disable';
  currentRow.hidden = !needsCurrentPassword;
  current.required = needsCurrentPassword;

  const needsNewPassword = action === 'enable' || action === 'changePassword' || action === 'resetPasswordWithRecovery';
  newRows.hidden = !needsNewPassword;
  next.required = confirmation.required = needsNewPassword;

  const needsRecoverySetup = action === 'enable' || action === 'changePassword' || action === 'setRecovery';
  recoverySetupRows.hidden = !needsRecoverySetup;
  recoveryQuestionInput.required = recoveryAnswerInput.required = confirmRecoveryAnswerInput.required = needsRecoverySetup;

  toggleChangeMode.hidden = !(mode === 'changePassword' && hasRecovery);
  toggleChangeMode.textContent = useCurrentPasswordForChange
    ? '改用密保问题验证修改'
    : '改用当前密码验证并重设密保';

  submit.textContent = {
    enable: '启用应用锁',
    changePassword: '保存新密码与密保',
    resetPasswordWithRecovery: '验证密保并保存新密码',
    setRecovery: hasRecovery ? '更新密保问题' : '保存密保问题',
    disable: '确认停用应用锁',
  }[action];

  if (action === 'disable') {
    description.textContent = '停用后不再要求应用锁密码，凭据将还原为未加密状态。';
  } else if (action === 'enable') {
    description.textContent = '启用应用锁时需同时设置密保问题与答案；以后修改密码时回答密保问题即可设置新密码。';
  } else if (action === 'resetPasswordWithRecovery') {
    description.textContent = '回答下方密保问题正确后，将设置新密码并替代旧密码（应用会暂停后台服务并核对迁移结果）。';
  } else if (action === 'setRecovery') {
    description.textContent = hasRecovery
      ? '输入当前密码后可更新密保问题与答案，修改后立即生效。'
      : '输入当前密码后设置密保问题与答案；以后忘记或修改密码时可直接通过密保验证。';
  } else {
    description.textContent = hasRecovery
      ? '输入当前密码、新密码与新的密保问题和答案；应用将暂停后台服务并核对迁移结果。'
      : '尚未设置密保问题，修改密码时请验证当前密码并补设密保问题与答案。';
  }
}

function setBusy(busy) {
  for (const panel of [form, policyForm]) {
    panel.setAttribute('aria-busy', String(busy));
    for (const field of panel.querySelectorAll('input, select, button')) field.disabled = busy;
  }
  close.disabled = switchPolicy.disabled = busy;
}

switchPolicy.addEventListener('click', () => {
  const showPolicy = policyForm.hidden;
  form.hidden = showPolicy;
  policyForm.hidden = !showPolicy;
  switchPolicy.textContent = showPolicy ? '返回密码设置' : '自动锁定设置';
  message.classList.remove('saved');
  message.textContent = showPolicy ? hotkeyError : '';
  clearFormInputs();
  if (showPolicy) {
    description.textContent = '启用应用锁后，每次启动都需要解锁。';
    idleTimeout.focus();
  } else {
    updateFields();
    focusPrimaryInput();
  }
});

actions.addEventListener('change', () => {
  useCurrentPasswordForChange = false;
  message.classList.remove('saved');
  message.textContent = '';
  clearFormInputs();
  updateFields();
  focusPrimaryInput();
});

toggleChangeMode.addEventListener('click', () => {
  useCurrentPasswordForChange = !useCurrentPasswordForChange;
  message.classList.remove('saved');
  message.textContent = '';
  clearFormInputs();
  updateFields();
  focusPrimaryInput();
});

close.addEventListener('click', () => {
  void bridge.close().catch(() => { message.textContent = '无法关闭设置窗口，请使用窗口关闭按钮。'; });
});

void bridge.getStatus().then(state => {
  enabled = Boolean(state.enabled);
  hasRecovery = Boolean(state.hasRecovery && state.recoveryQuestion);
  recoveryQuestion = String(state.recoveryQuestion || '');
  if (enabled) {
    idleTimeout.value = state.policy.idleTimeoutMinutes;
    trayLock.checked = state.policy.lockOnMinimizeToTray;
    lockHotkey.value = state.policy.lockHotkey;
    hotkeyError = state.hotkeyError;
    switchPolicy.hidden = false;
  }
  updateFields();
  form.hidden = false;
  focusPrimaryInput();
}).catch(() => {
  description.textContent = '无法读取应用锁状态。';
  close.textContent = '关闭';
});

form.addEventListener('submit', async event => {
  event.preventDefault();
  message.classList.remove('saved');
  const action = effectiveAction();
  const needsNewPassword = action === 'enable' || action === 'changePassword' || action === 'resetPasswordWithRecovery';
  const needsRecoverySetup = action === 'enable' || action === 'changePassword' || action === 'setRecovery';

  if (needsNewPassword && next.value !== confirmation.value) {
    message.textContent = '两次输入的新密码不一致。';
    confirmation.focus();
    return;
  }
  if (needsRecoverySetup && recoveryAnswerInput.value.trim() !== confirmRecoveryAnswerInput.value.trim()) {
    message.textContent = '两次输入的密保答案不一致。';
    confirmRecoveryAnswerInput.focus();
    return;
  }

  let fields;
  if (action === 'enable') {
    fields = {
      password: next.value,
      recoveryQuestion: recoveryQuestionInput.value,
      recoveryAnswer: recoveryAnswerInput.value,
    };
  } else if (action === 'disable') {
    fields = { password: current.value };
  } else if (action === 'resetPasswordWithRecovery') {
    fields = {
      recoveryAnswer: verifyRecoveryAnswer.value,
      newPassword: next.value,
    };
  } else if (action === 'setRecovery') {
    fields = {
      currentPassword: current.value,
      recoveryQuestion: recoveryQuestionInput.value,
      recoveryAnswer: recoveryAnswerInput.value,
    };
  } else {
    fields = {
      currentPassword: current.value,
      newPassword: next.value,
      recoveryQuestion: recoveryQuestionInput.value,
      recoveryAnswer: recoveryAnswerInput.value,
    };
  }

  clearFormInputs({ keepQuestion: action === 'setRecovery' });
  setBusy(true);
  message.textContent = action === 'setRecovery'
    ? '正在验证当前密码并保存密保问题…'
    : '正在校验并核对凭据状态，请勿关闭应用。';
  try {
    const result = await bridge.submit(action, fields);
    if (!result.ok) {
      message.textContent = result.message;
      if (result.restartRequired) {
        form.hidden = switchPolicy.hidden = true;
        description.textContent = '本次操作尚未确认，请退出并重新打开应用以恢复。';
        close.textContent = '退出 xwechat';
      } else if (result.reopenRequired) {
        form.hidden = switchPolicy.hidden = true;
        description.textContent = '应用锁状态已变更，请关闭窗口后重新打开设置。';
        close.textContent = '关闭';
      }
    } else if (result.recoverySaved) {
      hasRecovery = Boolean(result.hasRecovery && result.recoveryQuestion);
      recoveryQuestion = String(result.recoveryQuestion || '');
      recoveryQuestionInput.value = '';
      updateFields();
      message.classList.add('saved');
      message.textContent = '密保问题已保存。';
    } else {
      form.hidden = switchPolicy.hidden = true;
      description.textContent = result.needsUnlock
        ? '迁移已确认。继续后请使用新密码解锁。' : '应用锁已停用，数据已重新开放。';
      message.textContent = '';
      close.textContent = result.needsUnlock ? '继续解锁' : '返回 xwechat';
    }
  } catch {
    message.textContent = '无法确认操作状态，请关闭窗口后检查应用。';
    form.hidden = switchPolicy.hidden = true;
    close.textContent = '关闭';
  } finally {
    setBusy(false);
    if (form.hidden) close.focus();
    else focusPrimaryInput();
  }
});

policyForm.addEventListener('submit', async event => {
  event.preventDefault();
  setBusy(true);
  message.textContent = '';
  message.classList.remove('saved');
  try {
    const result = await bridge.submit('updatePolicy', {
      idleTimeoutMinutes: Number(idleTimeout.value),
      lockOnMinimizeToTray: trayLock.checked,
      lockHotkey: lockHotkey.value.trim(),
    });
    if (result.ok) hotkeyError = result.hotkeyError;
    message.classList.toggle('saved', result.ok && !result.hotkeyError);
    message.textContent = result.ok ? result.hotkeyError || savedMessage : result.message;
    if (result.restartRequired || result.reopenRequired) {
      policyForm.hidden = switchPolicy.hidden = true;
      close.textContent = result.restartRequired ? '退出 xwechat' : '关闭';
    }
  } catch {
    message.textContent = '无法确认自动锁定设置是否保存，请关闭窗口后重新检查。';
    policyForm.hidden = switchPolicy.hidden = true;
    close.textContent = '关闭';
  } finally {
    setBusy(false);
    if (policyForm.hidden) close.focus();
    else (message.textContent === savedMessage ? policyForm.querySelector('button') : lockHotkey).focus();
  }
});
