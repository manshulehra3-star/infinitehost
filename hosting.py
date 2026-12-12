"""Hosting Intelligence cog for INFINITE CORE.

Uses explicitly configured read-only health endpoints. It never executes shell
commands or changes VPS/Pterodactyl resources. Configure optional URLs in .env.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import aiohttp
import discord
from discord.ext import commands
from database import db
from config import OWNER_ID


def staff_check():
    async def predicate(ctx):
        return bool(ctx.guild and (ctx.author.id == OWNER_ID or
                    ctx.author.guild_permissions.manage_guild or
                    ctx.author.guild_permissions.administrator))
    return commands.check(predicate)


def _urls(env_name: str) -> list[str]:
    values = [v.strip() for v in os.getenv(env_name, "").split(",") if v.strip()]
    # Only permit HTTP(S) URLs; never accept arbitrary schemes.
    return [v for v in values if urlparse(v).scheme in {"http", "https"} and urlparse(v).netloc]


class HostingIntelligence(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        db("""CREATE TABLE IF NOT EXISTS hosting_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL,
            service TEXT NOT NULL, endpoint TEXT NOT NULL, status TEXT NOT NULL,
            http_code INTEGER DEFAULT 0, checked_at INTEGER NOT NULL, detail TEXT DEFAULT '')""")
        db("""CREATE TABLE IF NOT EXISTS hosting_settings (
            guild_id INTEGER PRIMARY KEY, alerts_enabled INTEGER NOT NULL DEFAULT 1)""")

    async def _check(self, guild_id: int, service: str, urls: list[str]):
        results = []
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for url in urls[:12]:
                status, code, detail = "unknown", 0, ""
                try:
                    async with session.get(url, allow_redirects=True) as response:
                        code = response.status
                        status = "online" if 200 <= code < 400 else "degraded"
                        detail = f"HTTP {code}"
                except (aiohttp.ClientError, TimeoutError) as exc:
                    status, detail = "offline", type(exc).__name__
                db("INSERT INTO hosting_checks(guild_id,service,endpoint,status,http_code,checked_at,detail) VALUES(?,?,?,?,?,?,?)",
                   (guild_id, service, url[:500], status, code, int(time.time()), detail))
                results.append((url, status, detail))
        return results

    async def _report(self, ctx, title, results):
        if not results:
            return await ctx.reply(f"**{title}**\nNo endpoint configured. Add the relevant URL(s) to `.env` and restart the bot.", mention_author=False)
        lines = [f"{'🟢' if s == 'online' else '🟠' if s == 'degraded' else '🔴'} `{urlparse(u).netloc}` — **{s.upper()}** ({d})" for u, s, d in results]
        await ctx.reply(embed=discord.Embed(title=title, description="\n".join(lines)[:4000], color=0x7137D8), mention_author=False)

    @commands.command(name="hosting-dashboard")
    @staff_check()
    async def hosting_dashboard(self, ctx):
        rows = db("SELECT service,status,COUNT(*) AS n FROM hosting_checks WHERE guild_id=? AND id IN (SELECT MAX(id) FROM hosting_checks WHERE guild_id=? GROUP BY endpoint) GROUP BY service,status", (ctx.guild.id, ctx.guild.id), "all")
        lines = [f"**{r['service']}** · {r['status']}: {r['n']}" for r in rows]
        await ctx.reply("**INFINITE CORE • Hosting Overview**\n" + ("\n".join(lines) if lines else "No health checks recorded yet. Configure endpoint URLs in `.env`."), mention_author=False)

    @commands.command(name="node-monitor")
    @staff_check()
    async def node_monitor(self, ctx):
        await self._report(ctx, "Node Health Checks", await self._check(ctx.guild.id, "node", _urls("NODE_HEALTH_URLS")))

    @commands.command(name="vps-monitor")
    @staff_check()
    async def vps_monitor(self, ctx):
        await self._report(ctx, "VPS Health Checks", await self._check(ctx.guild.id, "vps", _urls("VPS_HEALTH_URLS")))

    @commands.command(name="mc-monitor")
    @staff_check()
    async def mc_monitor(self, ctx):
        await self._report(ctx, "Minecraft Service Health", await self._check(ctx.guild.id, "minecraft", _urls("MC_HEALTH_URLS")))

    @commands.command(name="panel-health")
    @staff_check()
    async def panel_health(self, ctx):
        urls = _urls("PANEL_HEALTH_URL")
        await self._report(ctx, "Panel Health", await self._check(ctx.guild.id, "panel", urls))

    @commands.command(name="wings-health")
    @staff_check()
    async def wings_health(self, ctx):
        await self._report(ctx, "Wings Health", await self._check(ctx.guild.id, "wings", _urls("WINGS_HEALTH_URLS")))

    @commands.command(name="resource-report")
    @staff_check()
    async def resource_report(self, ctx):
        url = os.getenv("HOSTING_METRICS_URL", "").strip()
        if not url or urlparse(url).scheme not in {"http", "https"} or not urlparse(url).netloc:
            return await ctx.reply("Resource metrics API is not configured. Set `HOSTING_METRICS_URL` to an authorized read-only JSON endpoint. No CPU/RAM/Disk values will be guessed.", mention_author=False)
        headers = {}
        token = os.getenv("HOSTING_METRICS_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
                async with session.get(url) as response:
                    if response.status != 200:
                        return await ctx.reply(f"Metrics API returned HTTP {response.status}.", mention_author=False)
                    data = await response.json(content_type=None)
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object")
            allowed = ("cpu", "ram", "memory", "disk", "load", "uptime")
            lines = [f"**{k.upper()}:** {str(data[k])[:160]}" for k in allowed if k in data]
            await ctx.reply("**Hosting Resource Report**\n" + ("\n".join(lines) if lines else "Metrics API returned no recognized fields."), mention_author=False)
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            await ctx.reply(f"Could not read metrics API: `{type(exc).__name__}`.", mention_author=False)

    @commands.command(name="outage-history")
    @staff_check()
    async def outage_history(self, ctx):
        rows = db("SELECT service,endpoint,status,checked_at,detail FROM hosting_checks WHERE guild_id=? AND status!='online' ORDER BY id DESC LIMIT 10", (ctx.guild.id,), "all")
        if not rows:
            return await ctx.reply("No recorded degraded/offline checks for this server.", mention_author=False)
        lines = [f"<t:{r['checked_at']}:R> · **{r['service']}** `{urlparse(r['endpoint']).netloc}` · {r['status']} ({r['detail']})" for r in rows]
        await ctx.reply("**Recent service incidents (health-check history)**\n" + "\n".join(lines), mention_author=False)

    @commands.command(name="maintenance-alert")
    @staff_check()
    async def maintenance_alert(self, ctx, channel: discord.TextChannel, *, message: str):
        if len(message) > 1500:
            return await ctx.reply("Maintenance notice must be 1500 characters or fewer.", mention_author=False)
        await channel.send(embed=discord.Embed(title="Scheduled Maintenance Notice", description=message, color=0xE0A12E))
        await ctx.reply(f"Maintenance notice posted in {channel.mention}.", mention_author=False)

    @commands.command(name="hosting-alerts")
    @staff_check()
    async def hosting_alerts(self, ctx, setting: str = "show"):
        if setting.lower() == "show":
            row = db("SELECT alerts_enabled FROM hosting_settings WHERE guild_id=?", (ctx.guild.id,), "one")
            return await ctx.reply(f"Hosting alerts: **{'ON' if not row or row['alerts_enabled'] else 'OFF'}**", mention_author=False)
        if setting.lower() not in {"on", "off"}:
            return await ctx.reply("Usage: `!hosting-alerts on|off`", mention_author=False)
        enabled = int(setting.lower() == "on")
        db("INSERT INTO hosting_settings(guild_id,alerts_enabled) VALUES(?,?) ON CONFLICT(guild_id) DO UPDATE SET alerts_enabled=excluded.alerts_enabled", (ctx.guild.id, enabled))
        await ctx.reply(f"Hosting alert preference saved: **{setting.upper()}**. Automated notifications require an alert worker/channel configuration.", mention_author=False)


async def setup(bot):
    await bot.add_cog(HostingIntelligence(bot))
