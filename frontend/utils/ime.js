export const isImeComposing = (event) => Boolean(
  event?.isComposing
  || event?.keyCode === 229
  || event?.which === 229
  || event?.target?.composing
)
