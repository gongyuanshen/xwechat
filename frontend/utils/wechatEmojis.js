// Built-in standard WeChat default emoji catalog backed by local /wxemoji/* assets (zero external network requests).

const makeItem = (code, file) => ({
  code,
  label: code.slice(1, -1),
  src: `/wxemoji/${file}`
})

export const WECHAT_EMOJI_CATEGORIES = Object.freeze([
  Object.freeze({
    id: 'faces',
    label: '表情',
    items: Object.freeze([
      makeItem('[微笑]', 'Expression_1@2x.png'),
      makeItem('[撇嘴]', 'Expression_2@2x.png'),
      makeItem('[色]', 'Expression_3@2x.png'),
      makeItem('[发呆]', 'Expression_4@2x.png'),
      makeItem('[得意]', 'Expression_5@2x.png'),
      makeItem('[流泪]', 'Expression_6@2x.png'),
      makeItem('[害羞]', 'Expression_7@2x.png'),
      makeItem('[闭嘴]', 'Expression_8@2x.png'),
      makeItem('[睡]', 'Expression_9@2x.png'),
      makeItem('[大哭]', 'Expression_10@2x.png'),
      makeItem('[尴尬]', 'Expression_11@2x.png'),
      makeItem('[发怒]', 'Expression_12@2x.png'),
      makeItem('[调皮]', 'Expression_13@2x.png'),
      makeItem('[呲牙]', 'Expression_14@2x.png'),
      makeItem('[惊讶]', 'Expression_15@2x.png'),
      makeItem('[难过]', 'Expression_16@2x.png'),
      makeItem('[酷]', 'Expression_17@2x.png'),
      makeItem('[囧]', 'Expression_18@2x.png'),
      makeItem('[抓狂]', 'Expression_19@2x.png'),
      makeItem('[吐]', 'Expression_20@2x.png'),
      makeItem('[偷笑]', 'Expression_21@2x.png'),
      makeItem('[愉快]', 'Expression_22@2x.png'),
      makeItem('[白眼]', 'Expression_23@2x.png'),
      makeItem('[傲慢]', 'Expression_24@2x.png'),
      makeItem('[困]', 'Expression_26@2x.png'),
      makeItem('[惊恐]', 'Expression_27@2x.png'),
      makeItem('[流汗]', 'Expression_28@2x.png'),
      makeItem('[憨笑]', 'Expression_29@2x.png'),
      makeItem('[悠闲]', 'Expression_30@2x.png'),
      makeItem('[奋斗]', 'Expression_31@2x.png'),
      makeItem('[咒骂]', 'Expression_32@2x.png'),
      makeItem('[疑问]', 'Expression_33@2x.png'),
      makeItem('[嘘]', 'Expression_34@2x.png'),
      makeItem('[晕]', 'Expression_35@2x.png'),
      makeItem('[疯了]', 'Expression_36@2x.png'),
      makeItem('[衰]', 'Expression_37@2x.png'),
      makeItem('[骷髅]', 'Expression_38@2x.png'),
      makeItem('[敲打]', 'Expression_39@2x.png'),
      makeItem('[再见]', 'new/smiley_39b.png'),
      makeItem('[擦汗]', 'Expression_41@2x.png'),
      makeItem('[抠鼻]', 'Expression_42@2x.png'),
      makeItem('[鼓掌]', 'Expression_43@2x.png'),
      makeItem('[坏笑]', 'Expression_45@2x.png'),
      makeItem('[左哼哼]', 'Expression_46@2x.png'),
      makeItem('[右哼哼]', 'Expression_47@2x.png'),
      makeItem('[哈欠]', 'Expression_48@2x.png'),
      makeItem('[鄙视]', 'Expression_49@2x.png'),
      makeItem('[委屈]', 'Expression_50@2x.png'),
      makeItem('[快哭了]', 'Expression_51@2x.png'),
      makeItem('[阴险]', 'Expression_52@2x.png'),
      makeItem('[亲亲]', 'Expression_53@2x.png'),
      makeItem('[吓]', 'Expression_54@2x.png'),
      makeItem('[可怜]', 'Expression_55@2x.png'),
      makeItem('[奸笑]', 'new/2_02.png'),
      makeItem('[嘿哈]', 'new/2_04.png'),
      makeItem('[捂脸]', 'new/2_05.png'),
      makeItem('[机智]', 'new/2_06.png'),
      makeItem('[皱眉]', 'new/2_12.png'),
      makeItem('[汗]', 'new/Sweat.png'),
      makeItem('[天啊]', 'new/Shocked.png'),
      makeItem('[Emm]', 'new/Cold.png'),
      makeItem('[打脸]', 'new/Slap.png'),
      makeItem('[哇]', 'new/Wow.png'),
      makeItem('[翻白眼]', 'new/Boring.png'),
      makeItem('[让我看看]', 'new/LetMeSee.png'),
      makeItem('[叹气]', 'new/Sigh.png'),
      makeItem('[苦涩]', 'new/Hurt.png'),
      makeItem('[裂开]', 'new/Broken.png'),
      makeItem('[脸红]', 'new/Flushed.png'),
      makeItem('[笑脸]', 'new/Happy.png'),
      makeItem('[破涕为笑]', 'new/Lol.png'),
      makeItem('[恐惧]', 'new/Terror.png'),
      makeItem('[无语]', 'new/Duh.png'),
      makeItem('[失望]', 'new/LetDown.png'),
      makeItem('[生病]', 'new/Sick.png')
    ])
  }),
  Object.freeze({
    id: 'gestures',
    label: '手势',
    items: Object.freeze([
      makeItem('[强]', 'Expression_80@2x.png'),
      makeItem('[弱]', 'Expression_81@2x.png'),
      makeItem('[握手]', 'Expression_82@2x.png'),
      makeItem('[胜利]', 'Expression_83@2x.png'),
      makeItem('[抱拳]', 'new/smiley_83b.png'),
      makeItem('[勾引]', 'Expression_85@2x.png'),
      makeItem('[拳头]', 'Expression_86@2x.png'),
      makeItem('[差劲]', 'Expression_87@2x.png'),
      makeItem('[爱你]', 'Expression_88@2x.png'),
      makeItem('[NO]', 'Expression_89@2x.png'),
      makeItem('[OK]', 'Expression_90@2x.png'),
      makeItem('[拥抱]', 'Expression_79@2x.png'),
      makeItem('[耶]', 'new/2_11.png'),
      makeItem('[合十]', 'new/Worship.png'),
      makeItem('[666]', 'new/666.png'),
      makeItem('[好的]', 'new/NoProb.png'),
      makeItem('[加油]', 'new/Addoil.png'),
      makeItem('[加油加油]', 'new/KeepFighting.png'),
      makeItem('[社会社会]', 'new/Social.png'),
      makeItem('[跳跳]', 'Expression_93@2x.png'),
      makeItem('[发抖]', 'Expression_94@2x.png'),
      makeItem('[转圈]', 'Expression_96@2x.png'),
      makeItem('[投降]', 'Expression_100@2x.png'),
      makeItem('[激动]', 'Expression_101@2x.png')
    ])
  }),
  Object.freeze({
    id: 'animals',
    label: '动物与生活',
    items: Object.freeze([
      makeItem('[旺柴]', 'new/Yellowdog.png'),
      makeItem('[小狗]', 'new/2_17.png'),
      makeItem('[猪头]', 'Expression_63@2x.png'),
      makeItem('[鸡]', 'new/2_14.png'),
      makeItem('[瓢虫]', 'Expression_74@2x.png'),
      makeItem('[吃瓜]', 'new/Watermelon.png'),
      makeItem('[西瓜]', 'Expression_57@2x.png'),
      makeItem('[啤酒]', 'Expression_58@2x.png'),
      makeItem('[咖啡]', 'Expression_61@2x.png'),
      makeItem('[茶]', 'new/2_07.png'),
      makeItem('[饭]', 'Expression_62@2x.png'),
      makeItem('[蛋糕]', 'Expression_69@2x.png'),
      makeItem('[篮球]', 'Expression_59@2x.png'),
      makeItem('[乒乓]', 'Expression_60@2x.png'),
      makeItem('[足球]', 'Expression_73@2x.png'),
      makeItem('[月亮]', 'Expression_76@2x.png'),
      makeItem('[太阳]', 'Expression_77@2x.png'),
      makeItem('[闪电]', 'Expression_70@2x.png'),
      makeItem('[菜刀]', 'Expression_56@2x.png'),
      makeItem('[炸弹]', 'Expression_71@2x.png'),
      makeItem('[便便]', 'Expression_75@2x.png')
    ])
  }),
  Object.freeze({
    id: 'blessings',
    label: '祝福',
    items: Object.freeze([
      makeItem('[玫瑰]', 'Expression_64@2x.png'),
      makeItem('[凋谢]', 'Expression_65@2x.png'),
      makeItem('[嘴唇]', 'Expression_66@2x.png'),
      makeItem('[爱心]', 'Expression_67@2x.png'),
      makeItem('[心碎]', 'Expression_68@2x.png'),
      makeItem('[飞吻]', 'Expression_92@2x.png'),
      makeItem('[礼物]', 'Expression_78@2x.png'),
      makeItem('[红包]', 'new/2_09.png'),
      makeItem('[福]', 'new/2_15.png'),
      makeItem('[發]', 'new/2_16.png'),
      makeItem('[烟花]', 'new/Fireworks.png'),
      makeItem('[爆竹]', 'new/Firecracker.png'),
      makeItem('[庆祝]', 'new/Party.png'),
      makeItem('[蜡烛]', 'new/2_10.png')
    ])
  })
])

export const ALL_WECHAT_EMOJIS = Object.freeze(
  WECHAT_EMOJI_CATEGORIES.flatMap((category) => category.items)
)

/**
 * Insert text (e.g. `[微笑]`) into `currentText` at `[selectionStart, selectionEnd]`.
 */
export function insertTextAtCursor(currentText, insertText, selectionStart, selectionEnd) {
  const source = String(currentText ?? '')
  const insertion = String(insertText ?? '')
  const maxPos = source.length
  const rawStart = Number.isInteger(selectionStart) ? selectionStart : maxPos
  const rawEnd = Number.isInteger(selectionEnd) ? selectionEnd : rawStart
  const start = Math.max(0, Math.min(maxPos, rawStart))
  const end = Math.max(start, Math.min(maxPos, rawEnd))
  const nextText = source.slice(0, start) + insertion + source.slice(end)
  return {
    nextText,
    nextCursor: start + insertion.length
  }
}
