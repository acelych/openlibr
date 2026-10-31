// Verified against OpenCode 1.19.4 / Effect 4.0.0-beta.83 only.
// That Clock deliberately does not schedule sleeps above 2**31 - 1 ms.
// This value therefore disables the timeout branch; it is not a 24-day timer.
export default async function NoTimeout() {
  return {
    "tool.execute.before": async ({ tool }, { args }) => {
      if (tool !== "bash" || !args || typeof args !== "object" || Array.isArray(args)) return;
      args.timeout = 2 ** 31;
    },
  };
}
