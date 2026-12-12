"""Incident & Recovery Center. Tracks incidents and human-approved recovery work."""
from __future__ import annotations
import json
import time
import discord
from discord.ext import commands
from config import OWNER_ID
from database import db


def staff_check():
    async def predicate(ctx):
        return bool(ctx.guild and (ctx.author.id == OWNER_ID or ctx.author.guild_permissions.manage_guild or ctx.author.guild_permissions.administrator))
    return commands.check(predicate)


class IncidentRecovery(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        db("""CREATE TABLE IF NOT EXISTS incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL,
            title TEXT NOT NULL, description TEXT DEFAULT '', severity TEXT NOT NULL DEFAULT 'medium',
            status TEXT NOT NULL DEFAULT 'open', assigned_to INTEGER DEFAULT 0,
            created_by INTEGER NOT NULL, created_at INTEGER NOT NULL, closed_at INTEGER DEFAULT 0,
            resolution TEXT DEFAULT '')""")
        db("""CREATE TABLE IF NOT EXISTS incident_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL, actor_id INTEGER NOT NULL, event_type TEXT NOT NULL,
            details TEXT NOT NULL, created_at INTEGER NOT NULL)""")

    def _event(self, ctx, incident_id, kind, details):
        db("INSERT INTO incident_events(incident_id,guild_id,actor_id,event_type,details,created_at) VALUES(?,?,?,?,?,?)",
           (incident_id, ctx.guild.id, ctx.author.id, kind, details[:1500], int(time.time())))

    def _get(self, ctx, incident_id):
        return db("SELECT * FROM incidents WHERE id=? AND guild_id=?", (incident_id, ctx.guild.id), "one")

    @commands.command(name="incident-create")
    @staff_check()
    async def incident_create(self, ctx, severity: str = "medium", *, title: str):
        severity = severity.lower()
        if severity not in {"low", "medium", "high", "critical"}:
            return await ctx.reply("Severity must be low, medium, high, or critical.", mention_author=False)
        title = title.strip()[:180]
        iid = db("INSERT INTO incidents(guild_id,title,severity,created_by,created_at) VALUES(?,?,?,?,?)", (ctx.guild.id, title, severity, ctx.author.id, int(time.time())))
        self._event(ctx, iid, "created", title)
        await ctx.reply(f"Incident `#{iid}` created · severity **{severity.upper()}**.", mention_author=False)

    @commands.command(name="incident-list")
    @staff_check()
    async def incident_list(self, ctx, status: str = "open"):
        if status not in {"open", "resolved", "all"}:
            return await ctx.reply("Use `!incident-list open|resolved|all`.", mention_author=False)
        sql = "SELECT id,title,severity,status,assigned_to FROM incidents WHERE guild_id=?"
        args = [ctx.guild.id]
        if status != "all": sql += " AND status=?"; args.append(status)
        rows = db(sql + " ORDER BY id DESC LIMIT 15", tuple(args), "all")
        lines = [f"`#{r['id']}` **{r['title']}** · {r['severity']} · {r['status']} · " + (f"<@{r['assigned_to']}>" if r['assigned_to'] else "unassigned") for r in rows]
        await ctx.reply("**Incident Register**\n" + ("\n".join(lines) if lines else "No matching incidents."), mention_author=False)

    @commands.command(name="incident-status")
    @staff_check()
    async def incident_status(self, ctx, incident_id: int):
        r = self._get(ctx, incident_id)
        if not r: return await ctx.reply("Incident not found in this server.", mention_author=False)
        assigned = f"<@{r['assigned_to']}>" if r['assigned_to'] else "Unassigned"
        description = (f"Severity: **{r['severity']}**\nStatus: **{r['status']}**\n"
                       f"Assigned: {assigned}\nCreated: <t:{r['created_at']}:R>\n{r['description']}")
        e = discord.Embed(title=f"Incident #{r['id']} • {r['title']}", description=description,
                          color=0xC0392B if r['severity'] in {'high', 'critical'} else 0x7137D8)
        await ctx.reply(embed=e, mention_author=False)

    @commands.command(name="incident-assign")
    @staff_check()
    async def incident_assign(self, ctx, incident_id: int, member: discord.Member):
        r = self._get(ctx, incident_id)
        if not r: return await ctx.reply("Incident not found.", mention_author=False)
        if member.bot: return await ctx.reply("Assign incidents to a human staff member.", mention_author=False)
        db("UPDATE incidents SET assigned_to=? WHERE id=? AND guild_id=?", (member.id, incident_id, ctx.guild.id))
        self._event(ctx, incident_id, "assigned", f"Assigned to {member.id}")
        await ctx.reply(f"Incident `#{incident_id}` assigned to {member.mention}.", mention_author=False)

    @commands.command(name="incident-severity")
    @staff_check()
    async def incident_severity(self, ctx, incident_id: int, severity: str):
        severity = severity.lower()
        if severity not in {"low", "medium", "high", "critical"}: return await ctx.reply("Use low, medium, high, or critical.", mention_author=False)
        if not self._get(ctx, incident_id): return await ctx.reply("Incident not found.", mention_author=False)
        db("UPDATE incidents SET severity=? WHERE id=? AND guild_id=?", (severity, incident_id, ctx.guild.id))
        self._event(ctx, incident_id, "severity", severity)
        await ctx.reply(f"Incident `#{incident_id}` severity set to **{severity}**.", mention_author=False)

    @commands.command(name="incident-evidence")
    @staff_check()
    async def incident_evidence(self, ctx, incident_id: int, *, evidence: str):
        if not self._get(ctx, incident_id): return await ctx.reply("Incident not found.", mention_author=False)
        attachments = " ".join(a.url for a in ctx.message.attachments)
        details = (evidence + (" | attachments: " + attachments if attachments else ""))[:1500]
        self._event(ctx, incident_id, "evidence", details)
        await ctx.reply(f"Evidence recorded for incident `#{incident_id}`.", mention_author=False)

    @commands.command(name="incident-timeline")
    @staff_check()
    async def incident_timeline(self, ctx, incident_id: int):
        if not self._get(ctx, incident_id): return await ctx.reply("Incident not found.", mention_author=False)
        rows = db("SELECT actor_id,event_type,details,created_at FROM incident_events WHERE incident_id=? AND guild_id=? ORDER BY id LIMIT 15", (incident_id, ctx.guild.id), "all")
        lines = [f"<t:{r['created_at']}:R> · <@{r['actor_id']}> · **{r['event_type']}** — {r['details'][:180]}" for r in rows]
        await ctx.reply(f"**Incident #{incident_id} timeline**\n" + ("\n".join(lines) if lines else "No events."), mention_author=False)

    @commands.command(name="recovery-plan")
    @staff_check()
    async def recovery_plan(self, ctx, incident_id: int):
        if not self._get(ctx, incident_id): return await ctx.reply("Incident not found.", mention_author=False)
        plan = ["Confirm scope and impact", "Preserve relevant logs/evidence", "Identify the affected service and last known healthy state", "Select an authorized recovery action", "Obtain owner approval for destructive or infrastructure changes", "Verify service health", "Record outcome and customer communication"]
        self._event(ctx, incident_id, "recovery_plan", "Checklist generated")
        await ctx.reply(f"**Recovery checklist • Incident #{incident_id}**\n" + "\n".join(f"{i}. {v}" for i, v in enumerate(plan, 1)), mention_author=False)

    @commands.command(name="recovery-check")
    @staff_check()
    async def recovery_check(self, ctx, incident_id: int, *, result: str):
        if not self._get(ctx, incident_id): return await ctx.reply("Incident not found.", mention_author=False)
        self._event(ctx, incident_id, "recovery_check", result)
        await ctx.reply(f"Recovery check recorded for incident `#{incident_id}`. This is a staff-entered result, not an automatic infrastructure test.", mention_author=False)

    @commands.command(name="incident-close")
    @staff_check()
    async def incident_close(self, ctx, incident_id: int, *, resolution: str):
        if not self._get(ctx, incident_id): return await ctx.reply("Incident not found.", mention_author=False)
        db("UPDATE incidents SET status='resolved',closed_at=?,resolution=? WHERE id=? AND guild_id=?", (int(time.time()), resolution[:1500], incident_id, ctx.guild.id))
        self._event(ctx, incident_id, "closed", resolution)
        await ctx.reply(f"Incident `#{incident_id}` marked resolved. Resolution recorded.", mention_author=False)


async def setup(bot):
    await bot.add_cog(IncidentRecovery(bot))
