import { spawnSync } from "node:child_process"
import { Plugin } from "@opencode/plugin"

export default Plugin.define({
  id: "op-guard",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", (event) => {
      const command = (event.input as { command?: string }).command ?? ""
      if (event.tool !== "shell" || !command) return
      const result = spawnSync("@hook@", {
        input: JSON.stringify({ tool_input: { command } }),
        encoding: "utf8",
        timeout: 10_000,
      })
      if (result.status === 2) throw new Error(result.stderr.trim())
    })
  },
})
