"""AI Operations Manager + Customer Intelligence commands for INFINITE CORE.

These commands store auditable staff tasks and customer-service notes. They do not
make payment, disciplinary, or destructive infrastructure decisions autonomously.
"""
import time
import discord
from discord.ext import commands
from config import OWNER_ID
from database import db


def staff_check():
    async def predicate(ctx):
        return bool(ctx.guild and (ctx.author.id == OWNER_ID or
                    ctx.author.guild_permissions.manage_guild or
                    ctx.author.guild_permissions.administrator))
    return commands.check(predicate)


def _now():
    return int(time.time())


def _customer_touch(guild_id, user_id, actor_id):
    db("INSERT INTO customer_records(guild_id,user_id,updated_by,updated_at) VALUES(?,?,?,?) "
       "ON CONFLICT(guild_id,user_id) DO UPDATE SET updated_by=excluded.updated_by, updated_at=excluded.updated_at",
       (guild_id, user_id, actor_id, _now()))


class AIManager(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ---------------- AI Operations Manager: 10 commands ----------------
    @commands.command(name="ai-ops")
    @staff_check()
    async def ai_ops(self, ctx):
        tasks_open = db("SELECT COUNT(*) AS n FROM ops_tasks WHERE guild_id=? AND status='open'", (ctx.guild.id,), "one")["n"]
        tasks_done = db("SELECT COUNT(*) AS n FROM ops_tasks WHERE guild_id=? AND status='completed'", (ctx.guild.id,), "one")["n"]
        e = discord.Embed(title="INFINITE CORE • AI Operations", color=0x7137D8)
        e.add_field(name="Open tasks", value=str(tasks_open), inline=True)
        e.add_field(name="Completed tasks", value=str(tasks_done), inline=True)
        e.add_field(name="Mode", value="Hybrid • staff approval for sensitive actions", inline=False)
        await ctx.reply(embed=e, mention_author=False)

    @commands.command(name="daily-plan")
    @staff_check()
    async def daily_plan(self, ctx):
        rows = db("SELECT id,title,assigned_to,priority FROM ops_tasks WHERE guild_id=? AND status='open' ORDER BY CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END, id LIMIT 15", (ctx.guild.id,), "all")
        lines = [f"`#{r['id']}` **{r['title']}** — <@{r['assigned_to']}> · {r['priority']}" for r in rows]
        await ctx.reply("**Daily operations plan**\n" + ("\n".join(lines) if lines else "No open tasks. Create tasks with `!task-create @staff title`."), mention_author=False)

    @commands.command(name="task-create")
    @staff_check()
    async def task_create(self, ctx, assignee: discord.Member, *, title: str):
        if assignee.bot or not (assignee.guild_permissions.manage_guild or assignee.guild_permissions.manage_channels or assignee.guild_permissions.administrator or assignee.id == OWNER_ID):
            return await ctx.reply("Assignee must be a configured server manager/staff member.", mention_author=False)
        title = title.strip()[:180]
        if not title:
            return await ctx.reply("Task title cannot be empty.", mention_author=False)
        task_id = db("INSERT INTO ops_tasks(guild_id,title,assigned_to,created_by,created_at) VALUES(?,?,?,?,?)", (ctx.guild.id, title, assignee.id, ctx.author.id, _now()))
        await ctx.reply(f"Created task `#{task_id}` for {assignee.mention}: **{title}**", mention_author=False)

    @commands.command(name="task-assign")
    @staff_check()
    async def task_assign(self, ctx, task_id: int, assignee: discord.Member):
        row = db("SELECT id,status FROM ops_tasks WHERE id=? AND guild_id=?", (task_id, ctx.guild.id), "one")
        if not row:
            return await ctx.reply("Task not found in this server.", mention_author=False)
        if assignee.bot or not (assignee.guild_permissions.manage_guild or assignee.guild_permissions.manage_channels or assignee.guild_permissions.administrator or assignee.id == OWNER_ID):
            return await ctx.reply("Assignee must be a configured server manager/staff member.", mention_author=False)
        db("UPDATE ops_tasks SET assigned_to=? WHERE id=? AND guild_id=?", (assignee.id, task_id, ctx.guild.id))
        await ctx.reply(f"Task `#{task_id}` assigned to {assignee.mention}.", mention_author=False)

    @commands.command(name="task-list")
    @staff_check()
    async def task_list(self, ctx, status: str = "open"):
        status = status.lower()
        if status not in {"open", "completed", "all"}:
            return await ctx.reply("Use `!task-list open`, `completed`, or `all`.", mention_author=False)
        if status == "all":
            rows = db("SELECT id,title,assigned_to,priority,status FROM ops_tasks WHERE guild_id=? ORDER BY id DESC LIMIT 20", (ctx.guild.id,), "all")
        else:
            rows = db("SELECT id,title,assigned_to,priority,status FROM ops_tasks WHERE guild_id=? AND status=? ORDER BY id DESC LIMIT 20", (ctx.guild.id, status), "all")
        lines = [f"`#{r['id']}` **{r['title']}** — <@{r['assigned_to']}> · {r['priority']} · {r['status']}" for r in rows]
        await ctx.reply("**Operations tasks**\n" + ("\n".join(lines) if lines else "No matching tasks."), mention_author=False)

    @commands.command(name="task-complete")
    @staff_check()
    async def task_complete(self, ctx, task_id: int):
        row = db("SELECT id FROM ops_tasks WHERE id=? AND guild_id=? AND status='open'", (task_id, ctx.guild.id), "one")
        if not row:
            return await ctx.reply("Open task not found.", mention_author=False)
        db("UPDATE ops_tasks SET status='completed',completed_at=? WHERE id=? AND guild_id=?", (_now(), task_id, ctx.guild.id))
        await ctx.reply(f"Task `#{task_id}` marked completed.", mention_author=False)

    @commands.command(name="task-priority")
    @staff_check()
    async def task_priority(self, ctx, task_id: int, priority: str):
        priority = priority.lower()
        if priority not in {"low", "normal", "high", "urgent"}:
            return await ctx.reply("Priority must be low, normal, high, or urgent.", mention_author=False)
        changed = db("UPDATE ops_tasks SET priority=? WHERE id=? AND guild_id=? AND status='open'", (priority, task_id, ctx.guild.id))
        row = db("SELECT id FROM ops_tasks WHERE id=? AND guild_id=?", (task_id, ctx.guild.id), "one")
        if not row:
            return await ctx.reply("Task not found.", mention_author=False)
        await ctx.reply(f"Task `#{task_id}` priority set to **{priority}**.", mention_author=False)

    @commands.command(name="ops-report")
    @staff_check()
    async def ops_report(self, ctx):
        rows = db("SELECT status,COUNT(*) AS n FROM ops_tasks WHERE guild_id=? GROUP BY status", (ctx.guild.id,), "all")
        counts = {r['status']: r['n'] for r in rows}
        overdue = db("SELECT COUNT(*) AS n FROM ops_tasks WHERE guild_id=? AND status='open' AND priority='urgent'", (ctx.guild.id,), "one")["n"]
        e = discord.Embed(title="Operations Report", description=f"Open: **{counts.get('open',0)}**\nCompleted: **{counts.get('completed',0)}**\nUrgent open: **{overdue}**", color=0x7137D8)
        await ctx.reply(embed=e, mention_author=False)

    @commands.command(name="ops-schedule")
    @staff_check()
    async def ops_schedule(self, ctx, time_24h: str = "show"):
        if time_24h.lower() == "show":
            row = db("SELECT daily_report_time,enabled FROM ops_schedules WHERE guild_id=?", (ctx.guild.id,), "one")
            return await ctx.reply(f"Daily report schedule: **{row['daily_report_time']}** (enabled: {bool(row['enabled'])})" if row else "No daily report time configured. Set one with `!ops-schedule HH:MM`.", mention_author=False)
        import re
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time_24h):
            return await ctx.reply("Use 24-hour time, for example `!ops-schedule 09:30`.", mention_author=False)
        db("INSERT INTO ops_schedules(guild_id,daily_report_time,enabled,updated_at) VALUES(?,?,1,?) ON CONFLICT(guild_id) DO UPDATE SET daily_report_time=excluded.daily_report_time,enabled=1,updated_at=excluded.updated_at", (ctx.guild.id, time_24h, _now()))
        await ctx.reply(f"Daily operations report time saved as **{time_24h}**. A scheduler worker is required to dispatch it automatically.", mention_author=False)

    @commands.command(name="ops-settings")
    @staff_check()
    async def ops_settings(self, ctx):
        row = db("SELECT daily_report_time,enabled FROM ops_schedules WHERE guild_id=?", (ctx.guild.id,), "one")
        await ctx.reply(f"**AI Operations settings**\nMode: Hybrid\nReport time: {row['daily_report_time'] if row else 'Not set'}\nSchedule enabled: {bool(row['enabled']) if row else False}\nSensitive actions: manual approval required.", mention_author=False)

    # ---------------- Customer Intelligence: 10 commands ----------------
    @commands.command(name="customer-profile")
    @staff_check()
    async def customer_profile(self, ctx, member: discord.Member):
        _customer_touch(ctx.guild.id, member.id, ctx.author.id)
        row = db("SELECT priority,risk_status,updated_at FROM customer_records WHERE guild_id=? AND user_id=?", (ctx.guild.id, member.id), "one")
        notes = db("SELECT COUNT(*) AS n FROM customer_notes WHERE guild_id=? AND user_id=?", (ctx.guild.id, member.id), "one")["n"]
        e = discord.Embed(title=f"Customer Profile • {member}", color=0x7137D8)
        e.add_field(name="Discord ID", value=str(member.id), inline=True)
        e.add_field(name="Priority", value=row['priority'], inline=True)
        e.add_field(name="Risk review", value=row['risk_status'], inline=True)
        e.add_field(name="Recorded notes", value=str(notes), inline=True)
        await ctx.reply(embed=e, mention_author=False)

    @commands.command(name="customer-history")
    @staff_check()
    async def customer_history(self, ctx, member: discord.Member):
        rows = db("SELECT id,kind,content,created_at FROM customer_notes WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 10", (ctx.guild.id, member.id), "all")
        lines = [f"`#{r['id']}` **{r['kind']}** · <t:{r['created_at']}:R>\n{r['content'][:180]}" for r in rows]
        await ctx.reply(f"**Customer history: {member.mention}**\n" + ("\n".join(lines) if lines else "No recorded history."), mention_author=False)

    @commands.command(name="customer-search")
    @staff_check()
    async def customer_search(self, ctx, *, query: str):
        query = query.strip()
        if query.isdigit():
            rows = db("SELECT user_id,priority,risk_status FROM customer_records WHERE guild_id=? AND user_id=?", (ctx.guild.id, int(query)), "all")
        else:
            rows = []
            for member in ctx.guild.members:
                if query.lower() in member.display_name.lower() or query.lower() in member.name.lower():
                    row = db("SELECT priority,risk_status FROM customer_records WHERE guild_id=? AND user_id=?", (ctx.guild.id, member.id), "one")
                    if row:
                        rows.append({"user_id": member.id, "priority": row['priority'], "risk_status": row['risk_status']})
                    if len(rows) >= 10:
                        break
        lines = [f"<@{r['user_id']}> · {r['priority']} · risk: {r['risk_status']}" for r in rows]
        await ctx.reply("**Customer search**\n" + ("\n".join(lines) if lines else "No recorded customer matched."), mention_author=False)

    @commands.command(name="customer-priority")
    @staff_check()
    async def customer_priority(self, ctx, member: discord.Member, priority: str):
        priority = priority.lower()
        if priority not in {"normal", "high", "vip"}:
            return await ctx.reply("Priority must be normal, high, or vip.", mention_author=False)
        _customer_touch(ctx.guild.id, member.id, ctx.author.id)
        db("UPDATE customer_records SET priority=?,updated_by=?,updated_at=? WHERE guild_id=? AND user_id=?", (priority, ctx.author.id, _now(), ctx.guild.id, member.id))
        await ctx.reply(f"{member.mention} customer priority set to **{priority}**.", mention_author=False)

    @commands.command(name="customer-feedback")
    @staff_check()
    async def customer_feedback(self, ctx, member: discord.Member, stars: int, *, comment: str):
        if stars < 1 or stars > 5:
            return await ctx.reply("Rating must be between 1 and 5.", mention_author=False)
        _customer_touch(ctx.guild.id, member.id, ctx.author.id)
        db("INSERT INTO customer_notes(guild_id,user_id,kind,content,created_by,created_at) VALUES(?,?,?,?,?,?)", (ctx.guild.id, member.id, "feedback", f"{stars}/5 — {comment[:800]}", ctx.author.id, _now()))
        await ctx.reply(f"Feedback for {member.mention} recorded ({stars}/5).", mention_author=False)

    @commands.command(name="customer-complaints")
    @staff_check()
    async def customer_complaints(self, ctx, member: discord.Member, *, complaint: str):
        _customer_touch(ctx.guild.id, member.id, ctx.author.id)
        db("INSERT INTO customer_notes(guild_id,user_id,kind,content,created_by,created_at) VALUES(?,?,?,?,?,?)", (ctx.guild.id, member.id, "complaint", complaint[:1000], ctx.author.id, _now()))
        await ctx.reply(f"Complaint recorded for {member.mention}.", mention_author=False)

    @commands.command(name="customer-risk")
    @staff_check()
    async def customer_risk(self, ctx, member: discord.Member, status: str, *, note: str):
        status = status.lower()
        if status not in {"clear", "review", "flagged"}:
            return await ctx.reply("Risk status must be clear, review, or flagged. Add a factual note.", mention_author=False)
        _customer_touch(ctx.guild.id, member.id, ctx.author.id)
        db("UPDATE customer_records SET risk_status=?,updated_by=?,updated_at=? WHERE guild_id=? AND user_id=?", (status, ctx.author.id, _now(), ctx.guild.id, member.id))
        db("INSERT INTO customer_notes(guild_id,user_id,kind,content,created_by,created_at) VALUES(?,?,?,?,?,?)", (ctx.guild.id, member.id, "risk_review", note[:800], ctx.author.id, _now()))
        await ctx.reply(f"Risk review for {member.mention} set to **{status}**. This is a staff assessment, not an automatic fraud finding.", mention_author=False)

    @commands.command(name="customer-stats")
    @staff_check()
    async def customer_stats(self, ctx):
        total = db("SELECT COUNT(*) AS n FROM customer_records WHERE guild_id=?", (ctx.guild.id,), "one")["n"]
        complaints = db("SELECT COUNT(*) AS n FROM customer_notes WHERE guild_id=? AND kind='complaint'", (ctx.guild.id,), "one")["n"]
        flagged = db("SELECT COUNT(*) AS n FROM customer_records WHERE guild_id=? AND risk_status='flagged'", (ctx.guild.id,), "one")["n"]
        await ctx.reply(f"**Customer statistics**\nRecorded customers: {total}\nComplaints recorded: {complaints}\nStaff-flagged for review: {flagged}", mention_author=False)

    @commands.command(name="customer-followup")
    @staff_check()
    async def customer_followup(self, ctx, member: discord.Member, *, note: str):
        _customer_touch(ctx.guild.id, member.id, ctx.author.id)
        followup_id = db("INSERT INTO customer_followups(guild_id,user_id,note,created_by,created_at) VALUES(?,?,?,?,?)", (ctx.guild.id, member.id, note[:800], ctx.author.id, _now()))
        db("INSERT INTO customer_notes(guild_id,user_id,kind,content,created_by,created_at) VALUES(?,?,?,?,?,?)", (ctx.guild.id, member.id, "followup", f"Follow-up #{followup_id}: {note[:700]}", ctx.author.id, _now()))
        await ctx.reply(f"Follow-up `#{followup_id}` recorded for {member.mention}. Staff reminder scheduling will be connected with the Workflow Engine.", mention_author=False)

    @commands.command(name="customer-report")
    @staff_check()
    async def customer_report(self, ctx, member: discord.Member):
        _customer_touch(ctx.guild.id, member.id, ctx.author.id)
        row = db("SELECT priority,risk_status FROM customer_records WHERE guild_id=? AND user_id=?", (ctx.guild.id, member.id), "one")
        notes = db("SELECT kind,COUNT(*) AS n FROM customer_notes WHERE guild_id=? AND user_id=? GROUP BY kind", (ctx.guild.id, member.id), "all")
        counts = {r['kind']: r['n'] for r in notes}
        e = discord.Embed(title=f"Customer Report • {member}", color=0x7137D8)
        e.description = f"Priority: **{row['priority']}**\nRisk review: **{row['risk_status']}**\nFeedback: **{counts.get('feedback',0)}**\nComplaints: **{counts.get('complaint',0)}**\nFollow-ups: **{counts.get('followup',0)}**"
        await ctx.reply(embed=e, mention_author=False)


async def setup(bot):
    await bot.add_cog(AIManager(bot))
