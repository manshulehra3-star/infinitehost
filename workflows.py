"""Safe, allow-listed workflow automation for INFINITE CORE.

Workflows cannot run arbitrary Python, shell commands, or infrastructure actions.
Only the built-in trigger/action pairs below are executable.
"""
from __future__ import annotations
import json
import time
import discord
from discord.ext import commands
from config import OWNER_ID
from database import db

TRIGGERS = {"member_join", "ticket_open", "manual"}
ACTIONS = {"send_welcome", "notify_staff", "log_only"}


def staff_check():
    async def predicate(ctx):
        return bool(ctx.guild and (ctx.author.id == OWNER_ID or ctx.author.guild_permissions.manage_guild or ctx.author.guild_permissions.administrator))
    return commands.check(predicate)


class WorkflowAutomation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        db("""CREATE TABLE IF NOT EXISTS workflows (
            id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL,
            name TEXT NOT NULL, trigger_name TEXT NOT NULL, action_name TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1, created_by INTEGER NOT NULL,
            created_at INTEGER NOT NULL, UNIQUE(guild_id,name))""")
        db("""CREATE TABLE IF NOT EXISTS workflow_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL, trigger_name TEXT NOT NULL,
            status TEXT NOT NULL, detail TEXT DEFAULT '', created_at INTEGER NOT NULL,
            dedupe_key TEXT NOT NULL UNIQUE)""")

    async def _run(self, guild, workflow, subject=None):
        dedupe = f"{workflow['id']}:{workflow['trigger_name']}:{getattr(subject, 'id', 'manual')}:{int(time.time() // 60)}"
        try:
            db("INSERT INTO workflow_runs(workflow_id,guild_id,trigger_name,status,detail,created_at,dedupe_key) VALUES(?,?,?,?,?,?,?)",
               (workflow['id'], guild.id, workflow['trigger_name'], "started", "", int(time.time()), dedupe))
        except Exception:
            return
        status, detail = "success", ""
        try:
            if workflow['action_name'] == "send_welcome" and subject is not None:
                channel_id = db("SELECT value FROM settings WHERE guild_id=? AND key='welcome_channel'", (guild.id,), "one")
                channel = guild.get_channel(int(channel_id['value'])) if channel_id and str(channel_id['value']).isdigit() else None
                if channel:
                    await channel.send(f"Welcome {subject.mention} to **{guild.name}**!")
                else:
                    status, detail = "skipped", "Welcome channel is not configured."
            elif workflow['action_name'] == "notify_staff":
                row = db("SELECT value FROM settings WHERE guild_id=? AND key='workflow_staff_channel'", (guild.id,), "one")
                channel = guild.get_channel(int(row['value'])) if row and str(row['value']).isdigit() else None
                if channel:
                    await channel.send(f"Workflow **{workflow['name']}** triggered: {workflow['trigger_name']}.")
                else:
                    status, detail = "skipped", "Workflow staff channel is not configured."
            else:
                detail = "Event recorded; no message action configured."
        except discord.HTTPException as exc:
            status, detail = "failed", f"Discord API error: {type(exc).__name__}"
        db("UPDATE workflow_runs SET status=?,detail=? WHERE dedupe_key=?", (status, detail, dedupe))

    async def _dispatch(self, guild, trigger, subject=None):
        rows = db("SELECT * FROM workflows WHERE guild_id=? AND trigger_name=? AND enabled=1", (guild.id, trigger), "all")
        for row in rows:
            await self._run(guild, row, subject)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        await self._dispatch(member.guild, "member_join", member)

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        if isinstance(channel, discord.TextChannel) and (channel.name.startswith("ticket-") or (channel.topic and "ticket" in channel.topic.lower())):
            await self._dispatch(channel.guild, "ticket_open", channel)

    @commands.command(name="workflow-create")
    @staff_check()
    async def workflow_create(self, ctx, name: str, trigger: str, action: str):
        name = name.strip().lower()[:40]
        trigger, action = trigger.lower(), action.lower()
        if trigger not in TRIGGERS or action not in ACTIONS:
            return await ctx.reply(f"Allowed triggers: `{', '.join(sorted(TRIGGERS))}`\nAllowed actions: `{', '.join(sorted(ACTIONS))}`", mention_author=False)
        try:
            wid = db("INSERT INTO workflows(guild_id,name,trigger_name,action_name,created_by,created_at) VALUES(?,?,?,?,?,?)", (ctx.guild.id, name, trigger, action, ctx.author.id, int(time.time())))
        except Exception:
            return await ctx.reply("Workflow name already exists or could not be saved.", mention_author=False)
        await ctx.reply(f"Workflow `#{wid}` **{name}** created: `{trigger}` → `{action}`.", mention_author=False)

    @commands.command(name="workflow-list")
    @staff_check()
    async def workflow_list(self, ctx):
        rows = db("SELECT id,name,trigger_name,action_name,enabled FROM workflows WHERE guild_id=? ORDER BY id DESC LIMIT 25", (ctx.guild.id,), "all")
        lines = [f"`#{r['id']}` **{r['name']}** · {r['trigger_name']} → {r['action_name']} · {'ON' if r['enabled'] else 'OFF'}" for r in rows]
        await ctx.reply("**Workflows**\n" + ("\n".join(lines) if lines else "No workflows created."), mention_author=False)

    @commands.command(name="workflow-edit")
    @staff_check()
    async def workflow_edit(self, ctx, workflow_id: int, trigger: str, action: str):
        trigger, action = trigger.lower(), action.lower()
        if trigger not in TRIGGERS or action not in ACTIONS: return await ctx.reply("Invalid trigger/action. Use `!workflow-create` for allowed values.", mention_author=False)
        changed = db("UPDATE workflows SET trigger_name=?,action_name=? WHERE id=? AND guild_id=?", (trigger, action, workflow_id, ctx.guild.id))
        row = db("SELECT id FROM workflows WHERE id=? AND guild_id=?", (workflow_id, ctx.guild.id), "one")
        if not row: return await ctx.reply("Workflow not found.", mention_author=False)
        await ctx.reply(f"Workflow `#{workflow_id}` updated.", mention_author=False)

    @commands.command(name="workflow-delete")
    @staff_check()
    async def workflow_delete(self, ctx, workflow_id: int):
        row = db("SELECT id FROM workflows WHERE id=? AND guild_id=?", (workflow_id, ctx.guild.id), "one")
        if not row: return await ctx.reply("Workflow not found.", mention_author=False)
        db("DELETE FROM workflows WHERE id=? AND guild_id=?", (workflow_id, ctx.guild.id))
        await ctx.reply(f"Workflow `#{workflow_id}` deleted.", mention_author=False)

    @commands.command(name="workflow-enable")
    @staff_check()
    async def workflow_enable(self, ctx, workflow_id: int):
        row = db("SELECT id FROM workflows WHERE id=? AND guild_id=?", (workflow_id, ctx.guild.id), "one")
        if not row: return await ctx.reply("Workflow not found.", mention_author=False)
        db("UPDATE workflows SET enabled=1 WHERE id=? AND guild_id=?", (workflow_id, ctx.guild.id))
        await ctx.reply(f"Workflow `#{workflow_id}` enabled.", mention_author=False)

    @commands.command(name="workflow-disable")
    @staff_check()
    async def workflow_disable(self, ctx, workflow_id: int):
        row = db("SELECT id FROM workflows WHERE id=? AND guild_id=?", (workflow_id, ctx.guild.id), "one")
        if not row: return await ctx.reply("Workflow not found.", mention_author=False)
        db("UPDATE workflows SET enabled=0 WHERE id=? AND guild_id=?", (workflow_id, ctx.guild.id))
        await ctx.reply(f"Workflow `#{workflow_id}` disabled.", mention_author=False)

    @commands.command(name="workflow-test")
    @staff_check()
    async def workflow_test(self, ctx, workflow_id: int):
        row = db("SELECT * FROM workflows WHERE id=? AND guild_id=?", (workflow_id, ctx.guild.id), "one")
        if not row: return await ctx.reply("Workflow not found.", mention_author=False)
        await self._run(ctx.guild, row, ctx.author)
        await ctx.reply(f"Test execution requested for workflow `#{workflow_id}`. Check `!workflow-history`.", mention_author=False)

    @commands.command(name="workflow-history")
    @staff_check()
    async def workflow_history(self, ctx):
        rows = db("SELECT workflow_id,status,detail,created_at FROM workflow_runs WHERE guild_id=? ORDER BY id DESC LIMIT 15", (ctx.guild.id,), "all")
        lines = [f"<t:{r['created_at']}:R> · workflow `#{r['workflow_id']}` · **{r['status']}** {r['detail'][:100]}" for r in rows]
        await ctx.reply("**Workflow execution history**\n" + ("\n".join(lines) if lines else "No workflow runs recorded."), mention_author=False)

    @commands.command(name="workflow-logs")
    @staff_check()
    async def workflow_logs(self, ctx):
        rows = db("SELECT workflow_id,status,detail,created_at FROM workflow_runs WHERE guild_id=? AND status IN ('failed','skipped') ORDER BY id DESC LIMIT 15", (ctx.guild.id,), "all")
        lines = [f"<t:{r['created_at']}:R> · `#{r['workflow_id']}` · {r['status']}: {r['detail'][:160]}" for r in rows]
        await ctx.reply("**Workflow errors / skipped actions**\n" + ("\n".join(lines) if lines else "No workflow errors recorded."), mention_author=False)

    @commands.command(name="workflow-import")
    @staff_check()
    async def workflow_import(self, ctx):
        if not ctx.message.attachments:
            return await ctx.reply("Attach a JSON file containing a list of {name, trigger, action} objects.", mention_author=False)
        attachment = ctx.message.attachments[0]
        if attachment.size > 64_000 or not attachment.filename.lower().endswith(".json"):
            return await ctx.reply("Import must be a .json file no larger than 64 KB.", mention_author=False)
        try:
            payload = json.loads((await attachment.read()).decode("utf-8"))
            if not isinstance(payload, list) or len(payload) > 50: raise ValueError("Expected a list of at most 50 workflows")
            prepared = []
            for item in payload:
                if not isinstance(item, dict): raise ValueError("Each workflow must be an object")
                name = str(item.get("name", "")).strip().lower()[:40]
                trigger, action = str(item.get("trigger", "")).lower(), str(item.get("action", "")).lower()
                if not name or trigger not in TRIGGERS or action not in ACTIONS: raise ValueError("Invalid name, trigger, or action")
                prepared.append((ctx.guild.id, name, trigger, action, ctx.author.id, int(time.time())))
            for row in prepared:
                db("INSERT OR IGNORE INTO workflows(guild_id,name,trigger_name,action_name,created_by,created_at) VALUES(?,?,?,?,?,?)", row)
            await ctx.reply(f"Validated {len(prepared)} workflow entries. Existing names were left unchanged.", mention_author=False)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            await ctx.reply(f"Import rejected: {str(exc)[:250]}", mention_author=False)


async def setup(bot):
    await bot.add_cog(WorkflowAutomation(bot))
