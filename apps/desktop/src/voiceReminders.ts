export type ReminderCandidate = {
  id: string;
  title: string;
  body: string;
  state: string;
  visible: boolean;
};

export function isAgendaReminderItem(item: ReminderCandidate): boolean {
  return item.state === "open" && item.visible && item.title.startsWith("Lembrete: ");
}

export function selectRemindersToSpeak(
  items: ReminderCandidate[],
  baselineIds: Set<string> | null,
  spokenIds: Set<string>,
): { nextBaseline: Set<string>; toSpeak: { id: string; speech: string }[]; nextSpoken: Set<string> } {
  const reminders = items.filter(isAgendaReminderItem);
  if (baselineIds === null) {
    return {
      nextBaseline: new Set(reminders.map(item => item.id)),
      toSpeak: [],
      nextSpoken: new Set(spokenIds),
    };
  }
  const nextBaseline = new Set(baselineIds);
  const nextSpoken = new Set(spokenIds);
  const toSpeak: { id: string; speech: string }[] = [];
  for (const item of reminders) {
    if (nextBaseline.has(item.id) || nextSpoken.has(item.id)) continue;
    nextSpoken.add(item.id);
    const cleanBody = item.body.trim();
    const full = cleanBody && cleanBody !== item.title.replace(/^Lembrete:\s*/, "")
      ? `${item.title}. ${cleanBody}`
      : item.title;
    toSpeak.push({ id: item.id, speech: full.slice(0, 300) });
  }
  return { nextBaseline, toSpeak, nextSpoken };
}
