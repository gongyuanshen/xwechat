'use strict';

const heading = document.querySelector('#heading');
const description = document.querySelector('#description');
const unlockForm = document.querySelector('#unlock-form');
const input = document.querySelector('#password');
const unlockSubmit = document.querySelector('#unlock-submit');
const openRecovery = document.querySelector('#open-recovery');

const recoveryForm = document.querySelector('#recovery-form');
const recoveryQuestionText = document.querySelector('#recovery-question-text');
const recoveryAnswer = document.querySelector('#recovery-answer');
const recoveryNewPassword = document.querySelector('#recovery-new-password');
const recoveryConfirmPassword = document.querySelector('#recovery-confirm-password');
const recoverySubmit = document.querySelector('#recovery-submit');
const backUnlock = document.querySelector('#back-unlock');

const message = document.querySelector('#message');

let hasRecovery = false;
let recoveryQuestion = '';
let mode = 'unlock';

function clearInputs() {
  for (const field of [input, recoveryAnswer, recoveryNewPassword, recoveryConfirmPassword]) {
    field.value = '';
  }
}

function setBusy(busy) {
  for (const form of [unlockForm, recoveryForm]) {
    form.setAttribute('aria-busy', String(busy));
    for (const el of form.querySelectorAll('input, button')) {
      el.disabled = busy;
    }
  }
}

function renderMode(nextMode, { preserveMessage = false } = {}) {
  mode = nextMode;
  clearInputs();
  if (!preserveMessage) {
    message.textContent = '';
    message.classList.remove('saved');
  }
  const inRecovery = mode === 'recovery' && hasRecovery;
  unlockForm.hidden = inRecovery;
  recoveryForm.hidden = !inRecovery;
  openRecovery.hidden = inRecovery || !hasRecovery;
  if (inRecovery) {
    heading.textContent = '通过密保问题修改密码';
    description.textContent = '回答密保问题后可设置新密码以替代旧密码。';
    recoveryQuestionText.textContent = recoveryQuestion;
    recoveryAnswer.focus();
  } else {
    heading.textContent = '应用已锁定';
    description.textContent = '输入应用锁密码后继续。';
    input.focus();
  }
}

openRecovery.addEventListener('click', () => {
  if (!hasRecovery) return;
  renderMode('recovery');
});

backUnlock.addEventListener('click', () => {
  renderMode('unlock');
});

void window.xwechatUnlock.getStatus().then(state => {
  hasRecovery = Boolean(state.hasRecovery && state.recoveryQuestion);
  recoveryQuestion = String(state.recoveryQuestion || '');
  recoveryQuestionText.textContent = recoveryQuestion;
  openRecovery.hidden = !hasRecovery;
  if (!state.ready) message.textContent = state.message || '后端未就绪，解锁前请确认应用仍在运行。';
  setBusy(false);
  input.focus();
}).catch(() => {
  message.textContent = '无法读取解锁状态，请关闭窗口后重新打开应用。';
});

unlockForm.addEventListener('submit', async event => {
  event.preventDefault();
  setBusy(true);
  const password = input.value;
  input.value = '';
  message.classList.remove('saved');
  message.textContent = '正在解锁…';
  try {
    const result = await window.xwechatUnlock.unlock(password);
    if (result.ok) return;
    message.textContent = result.message;
  } catch {
    message.textContent = '无法完成解锁，请关闭窗口后重新打开应用。';
  }
  setBusy(false);
  input.focus();
});

recoveryForm.addEventListener('submit', async event => {
  event.preventDefault();
  message.classList.remove('saved');
  if (recoveryNewPassword.value !== recoveryConfirmPassword.value) {
    message.textContent = '两次输入的新密码不一致。';
    recoveryConfirmPassword.focus();
    return;
  }
  const fields = {
    recoveryAnswer: recoveryAnswer.value,
    newPassword: recoveryNewPassword.value,
  };
  clearInputs();
  setBusy(true);
  message.textContent = '正在校验密保答案并更新密码，请勿关闭应用…';
  try {
    const result = await window.xwechatUnlock.recover(fields);
    if (result.ok) {
      if (typeof result.recoveryQuestion === 'string' && result.recoveryQuestion) {
        recoveryQuestion = result.recoveryQuestion;
      }
      hasRecovery = result.hasRecovery !== false && Boolean(recoveryQuestion);
      setBusy(false);
      message.classList.add('saved');
      message.textContent = '密码已修改，请使用新密码解锁。';
      renderMode('unlock', { preserveMessage: true });
      return;
    }
    message.textContent = result.message;
    if (result.restartRequired) {
      unlockForm.hidden = true;
      recoveryForm.hidden = true;
      openRecovery.hidden = true;
      heading.textContent = '需要重新打开应用';
      description.textContent = '本次操作尚未确认，请关闭窗口并重新打开应用以恢复。';
      return;
    }
  } catch {
    message.textContent = '无法确认密码修改状态，请关闭窗口后重新打开应用。';
    unlockForm.hidden = true;
    recoveryForm.hidden = true;
    openRecovery.hidden = true;
    return;
  }
  setBusy(false);
  recoveryAnswer.focus();
});
