from __future__ import annotations

import os
import re
import io
import json
import time
import math
import random
import asyncio
import sqlite3
import logging
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from discord.ext import commands
import wavelink
from discord.ext import voice_recv
from dotenv import load_dotenv

# ----------------------------- Configuration / Database -----------------------------
from config import (BASE_DIR, TOKEN, OWNER_ID, PREFIX, BOT_STATUS, EMBED_COLOR,
                    DB_PATH, ASSET_DIR, QR_PATH, LOG_LEVEL)
from database import conn, db, init_db, setting, set_setting

logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO),
                    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
log = logging.getLogger("INFINITE-CORE")

intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.message_content = True
intents.messages = True
intents.reactions = True
intents.invites = True
intents.voice_states = True

bot = commands.Bot(command_prefix=PREFIX, intents=intents, help_command=None,
                   case_insensitive=True, strip_after_prefix=True)

# ----------------------------- Helpers -----------------------------
def now_ts() -> int:
    return int(time.time())


def make_embed(title: str, description: str = "", color: Optional[int] = None) -> discord.Embed:
    e = discord.Embed(title=title, description=description, color=color or EMBED_COLOR,
                      timestamp=datetime.now(timezone.utc))
    e.set_footer(text="INFINITEHOST • POWERING YOUR SERVER DREAMS")
    return e


def is_owner():
    async def predicate(ctx):
        return ctx.author.id == OWNER_ID or await bot.is_owner(ctx.author)
    return commands.check(predicate)


def staff_or_admin(member: discord.Member) -> bool:
    return member.guild_permissions.manage_guild or member.guild_permissions.manage_channels or member.guild_permissions.administrator or member.id == OWNER_ID


async def send_error(ctx, message: str):
    await ctx.reply(embed=make_embed("⚠️ Something went wrong", message, 0xE74C3C), mention_author=False)


def channel_mention(channel_id: Optional[str]) -> str:
    return f"<#{channel_id}>" if channel_id else "Not configured"


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if d: parts.append(f"{d}d")
    if h: parts.append(f"{h}h")
    if m: parts.append(f"{m}m")
    if s and not parts: parts.append(f"{s}s")
    return " ".join(parts) or "0s"


def parse_on_off(value: str) -> bool:
    return value.lower() in {"on", "enable", "enabled", "true", "yes"}


async def get_text_channel(guild: discord.Guild, key: str):
    cid = setting(guild.id, key)
    return guild.get_channel(int(cid)) if cid and cid.isdigit() else None


async def send_log(guild: discord.Guild, message: discord.Embed):
    ch = await get_text_channel(guild, "payment_log_channel") or await get_text_channel(guild, "protection_log_channel")
    if ch:
        try:
            await ch.send(embed=message)
        except discord.HTTPException:
            pass


async def send_named_log(guild: discord.Guild, key: str, message: discord.Embed):
    ch = await get_text_channel(guild, key)
    if ch:
        try:
            await ch.send(embed=message)
        except discord.HTTPException:
            pass

# ----------------------------- Persistent UI -----------------------------
class HelpSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="Ticket System", emoji="🎟️", value="ticket"),
            discord.SelectOption(label="Verification", emoji="✅", value="verification"),
            discord.SelectOption(label="Welcome / Goodbye", emoji="👋", value="welcome"),
            discord.SelectOption(label="Review System", emoji="⭐", value="review"),
            discord.SelectOption(label="Economy & Shop", emoji="🪙", value="economy"),
            discord.SelectOption(label="Leveling", emoji="📈", value="leveling"),
            discord.SelectOption(label="Invites", emoji="💌", value="invites"),
            discord.SelectOption(label="Music", emoji="🎵", value="music"),
            discord.SelectOption(label="Payments", emoji="💳", value="payments"),
            discord.SelectOption(label="Moderation", emoji="🔨", value="moderation"),
            discord.SelectOption(label="Protection", emoji="🛡️", value="protection"),
            discord.SelectOption(label="Giveaways", emoji="🎁", value="giveaways"),
            discord.SelectOption(label="Admin Tools", emoji="👑", value="admin"),
            discord.SelectOption(label="Banner System", emoji="🖼️", value="banner"),
            discord.SelectOption(label="AI Chat & Roaster", emoji="🤖", value="ai"),
            discord.SelectOption(label="AI Voice", emoji="🎙️", value="aivoice"),
            discord.SelectOption(label="AI Operations", emoji="🧠", value="aiops"),
            discord.SelectOption(label="Customer Intelligence", emoji="👥", value="customers"),
        ]
        super().__init__(placeholder="📚 Select a command category...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        key = self.values[0]
        data = HELP_DATA[key]
        e = make_embed(data[0], data[1])
        e.add_field(name="Commands", value="\n".join(f"`{PREFIX}{c}` — {d}" for c, d in data[2]), inline=False)
        await interaction.response.edit_message(embed=e, view=HelpView())


class HelpView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        self.add_item(HelpSelect())


class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.select(placeholder="🎟️ Choose a support department...", min_values=1, max_values=1,
                       custom_id="ih:ticket:department", options=[
                           discord.SelectOption(label="General Support", emoji="🔧", value="General Support"),
                           discord.SelectOption(label="Billing & Payments", emoji="💳", value="Billing & Payments"),
                           discord.SelectOption(label="Premium Priority", emoji="💎", value="Premium Priority"),
                           discord.SelectOption(label="Partnership & Creator", emoji="🤝", value="Partnership & Creator"),
                           discord.SelectOption(label="Other Inquiries", emoji="❓", value="Other Inquiries"),
                       ])
    async def create_ticket(self, interaction: discord.Interaction, select: discord.ui.Select):
        department = select.values[0]
        guild = interaction.guild
        if guild is None:
            return await interaction.response.send_message("Use this button inside a server.", ephemeral=True)
        existing = db("SELECT channel_id FROM tickets WHERE guild_id=? AND opener_id=? AND status='open'", (guild.id, interaction.user.id), "one")
        if existing and guild.get_channel(existing["channel_id"]):
            return await interaction.response.send_message(f"You already have an open ticket: <#{existing['channel_id']}>", ephemeral=True)
        category_id = setting(guild.id, "ticket_category")
        category = guild.get_channel(int(category_id)) if category_id and category_id.isdigit() else None
        staff_role_id = setting(guild.id, "ticket_staff_role")
        overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False),
                      interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
                      guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True)}
        if staff_role_id and staff_role_id.isdigit():
            role = guild.get_role(int(staff_role_id))
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        number = db("SELECT COUNT(*) AS n FROM tickets WHERE guild_id=?", (guild.id,), "one")["n"] + 1
        slug = re.sub(r"[^a-z0-9]+", "-", department.lower()).strip("-")[:25]
        channel = await guild.create_text_channel(f"ticket-{slug}-{number:04d}"[:95], category=category, overwrites=overwrites,
                                                   topic=f"InfiniteHost ticket | department={department} | opener={interaction.user.id}")
        db("INSERT INTO tickets(channel_id,guild_id,opener_id,created_at) VALUES(?,?,?,?)",
           (channel.id, guild.id, interaction.user.id, now_ts()))
        e = make_embed(f"🎟️ Ticket #{number:04d}",
                       "**Welcome to InfiniteHost Support!**\n\nThank you for contacting our team. Please describe your issue clearly. A staff member will assist you as soon as possible.\n\n"
                       f"**👤 Client:** {interaction.user.mention}\n**📁 Department:** {department}\n**🕒 Opened:** <t:{now_ts()}:R>\n**📌 Status:** Waiting for staff\n\n"
                       "**Support guidelines**\n• Explain your issue clearly.\n• Attach relevant screenshots if needed.\n• Never share passwords, API keys or secret tokens.")
        e.set_thumbnail(url=interaction.user.display_avatar.url)
        banner = setting(guild.id, "ticket_banner")
        if banner: e.set_image(url=banner)
        await channel.send(content=interaction.user.mention, embed=e, view=TicketControlsView())
        await interaction.response.send_message(f"✅ Your ticket has been created: {channel.mention}", ephemeral=True)


class TicketControlsView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Claim Ticket", emoji="🙋", style=discord.ButtonStyle.success, custom_id="ih:ticket:claim")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild or not staff_or_admin(interaction.user):
            return await interaction.response.send_message("Only support staff can claim tickets.", ephemeral=True)
        db("UPDATE tickets SET claimed_by=? WHERE channel_id=?", (interaction.user.id, interaction.channel_id))
        await interaction.response.send_message(f"🙋 Ticket claimed by {interaction.user.mention}.")

    @discord.ui.button(label="Transcript", emoji="📄", style=discord.ButtonStyle.secondary, custom_id="ih:ticket:transcript")
    async def transcript(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild or not staff_or_admin(interaction.user):
            return await interaction.response.send_message("Only support staff can export transcripts.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        text = await build_transcript(interaction.channel)
        file = discord.File(io.BytesIO(text.encode("utf-8")), filename=f"transcript-{interaction.channel.id}.txt")
        await interaction.followup.send("🔐 Secure transcript generated.", file=file, ephemeral=True)

    @discord.ui.button(label="Close Ticket", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="ih:ticket:close")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        row = db("SELECT opener_id FROM tickets WHERE channel_id=?", (interaction.channel_id,), "one")
        if not row:
            return await interaction.response.send_message("This channel is not a registered ticket.", ephemeral=True)
        if interaction.user.id != row["opener_id"] and not staff_or_admin(interaction.user):
            return await interaction.response.send_message("Only the ticket owner or staff can close this ticket.", ephemeral=True)
        db("UPDATE tickets SET status='closed' WHERE channel_id=?", (interaction.channel_id,))
        try:
            opener = interaction.guild.get_member(row["opener_id"])
            if opener:
                await interaction.channel.set_permissions(opener, view_channel=True, send_messages=False, read_message_history=True)
        except discord.HTTPException:
            pass
        await interaction.response.send_message(f"🔒 Ticket closed by {interaction.user.mention}. Staff can still access the transcript.")
        await interaction.channel.delete(
    reason=f"Ticket closed by {interaction.user}"
)


async def build_transcript(channel: discord.TextChannel) -> str:
    lines = [f"Transcript for #{channel.name} ({channel.id})", "=" * 70]
    async for msg in channel.history(limit=1000, oldest_first=True):
        stamp = msg.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        body = msg.content or "[no text content]"
        if msg.attachments:
            body += " | Attachments: " + ", ".join(a.url for a in msg.attachments)
        lines.append(f"[{stamp}] {msg.author} ({msg.author.id}): {body}")
    return "\n".join(lines)


class VerifyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Verify Now", emoji="✅", style=discord.ButtonStyle.success, custom_id="ih:verify:now")
    async def verify(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        if not guild:
            return await interaction.response.send_message("Use this inside a server.", ephemeral=True)
        role_id = setting(guild.id, "verified_role")
        role = guild.get_role(int(role_id)) if role_id and role_id.isdigit() else None
        if not role:
            return await interaction.response.send_message("Verification role is not configured. Ask a server administrator.", ephemeral=True)
        try:
            await interaction.user.add_roles(role, reason="InfiniteHost verification")
            await interaction.response.send_message("✅ You are verified. Welcome!", ephemeral=True)
            await send_named_log(guild, "verify_log", make_embed("✅ Member Verified", f"{interaction.user.mention} completed verification."))
        except discord.Forbidden:
            await interaction.response.send_message("I cannot assign the verification role. Move my role above the verified role.", ephemeral=True)


class PaymentRequestView(discord.ui.View):
    def __init__(self, payment_id: int):
        super().__init__(timeout=86400)
        self.payment_id = payment_id

    @discord.ui.button(label="Verify Payment", emoji="📤", style=discord.ButtonStyle.success)
    async def submit(self, interaction: discord.Interaction, button: discord.ui.Button):
        row = db("SELECT * FROM payments WHERE id=?", (self.payment_id,), "one")
        if not row or row["user_id"] != interaction.user.id:
            return await interaction.response.send_message("This payment request does not belong to you.", ephemeral=True)
        await interaction.response.send_message("📸 Please upload your payment screenshot in this DM. The owner will review it manually.", ephemeral=True)


class PaymentReviewView(discord.ui.View):
    def __init__(self, payment_id: int):
        super().__init__(timeout=None)
        self.payment_id = payment_id

    @discord.ui.button(label="Approve Payment", emoji="✅", style=discord.ButtonStyle.success, custom_id="ih:payment:approve")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != OWNER_ID:
            return await interaction.response.send_message("Only the configured bot owner can approve payments.", ephemeral=True)
        await review_payment(interaction, self.payment_id, True)

    @discord.ui.button(label="Reject Payment", emoji="❌", style=discord.ButtonStyle.danger, custom_id="ih:payment:reject")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != OWNER_ID:
            return await interaction.response.send_message("Only the configured bot owner can reject payments.", ephemeral=True)
        await review_payment(interaction, self.payment_id, False)


async def review_payment(interaction: discord.Interaction, payment_id: int, approved: bool):
    row = db("SELECT * FROM payments WHERE id=?", (payment_id,), "one")
    if not row or row["status"] in ("approved", "rejected"):
        return await interaction.response.send_message("This payment has already been reviewed or does not exist.", ephemeral=True)
    status = "approved" if approved else "rejected"
    db("UPDATE payments SET status=?, reviewed_by=? WHERE id=?", (status, interaction.user.id, payment_id))
    user = bot.get_user(row["user_id"]) or await bot.fetch_user(row["user_id"])
    try:
        await user.send(embed=make_embed("✅ Payment Approved" if approved else "❌ Payment Rejected",
                                        f"Your payment request **#{payment_id}** for **₹{row['amount']:.2f}** has been **{status}** by the InfiniteHost owner.",
                                        0x2ECC71 if approved else 0xE74C3C))
    except discord.HTTPException:
        pass
    await interaction.response.send_message(f"Payment #{payment_id} marked **{status}**. User has been notified.", ephemeral=True)
    if interaction.guild:
        await send_named_log(interaction.guild, "payment_log_channel", make_embed("💳 Payment Decision", f"Payment **#{payment_id}** for <@{row['user_id']}> was **{status}** by {interaction.user.mention}. Amount: ₹{row['amount']:.2f}"))
    try:
        await interaction.message.edit(view=None)
    except discord.HTTPException:
        pass


class GiveawayJoinView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Enter Giveaway", emoji="🎉", style=discord.ButtonStyle.success, custom_id="ih:giveaway:join")
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        row = db("SELECT id,status FROM giveaways WHERE message_id=?", (interaction.message.id,), "one")
        if not row or row["status"] != "active":
            return await interaction.response.send_message("This giveaway is no longer active.", ephemeral=True)
        try:
            db("INSERT INTO giveaway_entries(giveaway_id,user_id) VALUES(?,?)", (row["id"], interaction.user.id))
            await interaction.response.send_message("🎉 You're entered in the giveaway!", ephemeral=True)
        except sqlite3.IntegrityError:
            await interaction.response.send_message("You're already entered!", ephemeral=True)

# ----------------------------- Help menu -----------------------------
HELP_DATA = {
    "ticket": ("🎟️ Ticket System", "Premium private support tickets.", [("ticket-setup #channel", "Interactive panel setup"), ("ticket-add @user", "Add a user"), ("ticket-remove @user", "Remove a user"), ("ticket-claim", "Claim current ticket"), ("ticket-rename name", "Rename current ticket"), ("ticket-close", "Close current ticket"), ("ticket-transcript", "Export transcript")]),
    "verification": ("✅ Verification", "Help protect your community with member verification.", [("verify-setup #channel", "Post verification panel"), ("verify", "Verify yourself"), ("verify-role @role", "Set verified role"), ("verify-message text", "Set panel description"), ("verify-log #channel", "Set verification log"), ("verify-bypass @user", "Verify a trusted member"), ("verify-reset @user", "Reset verification")]),
    "welcome": ("👋 Welcome / Goodbye", "Custom member join and leave messages.", [("welcome-setup #channel", "Set welcome channel"), ("welcome-test", "Preview welcome message"), ("welcome-message text", "Set welcome text"), ("welcome-image URL", "Set welcome banner"), ("goodbye-setup #channel", "Set goodbye channel"), ("goodbye-test", "Preview goodbye message"), ("goodbye-message text", "Set goodbye text")]),
    "review": ("⭐ Review System", "Collect and manage customer feedback.", [("review-setup #channel", "Set review channel"), ("review 5 comment", "Submit a review"), ("review-edit ID stars comment", "Edit your review"), ("review-delete ID", "Delete your review"), ("review-list", "List recent reviews"), ("review-stats", "Show rating statistics"), ("review-reply ID text", "Reply to a review")]),
    "economy": ("🪙 Economy & Shop", "Earn coins, transfer funds and browse digital products.", [("balance [@user]", "Check wallet and bank"), ("daily", "Claim daily coins"), ("work", "Earn coins"), ("deposit amount", "Move wallet coins to bank"), ("shop", "Browse or manage shop"), ("shop edit ID [PRICE] [STOCK] [NAME | DESCRIPTION]", "Edit a shop item (owner only)"), ("transfer @user amount", "Transfer coins"), ("leaderboard", "Economy leaderboard")]),
    "leveling": ("📈 Leveling", "XP and level rewards for active members.", [("rank [@user]", "Show member rank"), ("level-channel-setup #channel", "Set level-up channel"), ("level-role level @role", "Set level reward"), ("level-xp amount", "Set XP per message"), ("level-reset @user", "Reset member XP"), ("level-leaderboard", "Show top members"), ("level-message text", "Customize level-up message")]),
    "invites": ("💌 Invites", "Track member invites and invite rewards.", [("invites [@user]", "Show invite count"), ("invite-leaderboard", "Top inviters"), ("invite-setup", "Enable invite tracking"), ("invite-bonus @user amount", "Add bonus invites"), ("invite-remove @user amount", "Remove invite count"), ("invite-check @user", "Check invite details"), ("invite-rewards uses @role", "Set invite role reward")]),
    "music": ("🎵 Music", "Voice-channel music controls. Requires FFmpeg.", [("play URL/search", "Play or queue audio"), ("pause", "Pause playback"), ("resume", "Resume playback"), ("skip", "Skip current track"), ("stop", "Stop and clear queue"), ("queue", "Show queue"), ("nowplaying", "Show current track")]),
    "payments": ("💳 Payments", "Private payment requests with owner-reviewed proof.", [("pay-setup #channel", "Set owner review channel"), ("pay @user amount method", "DM a payment request"), ("payment-qr", "Save QR from attachment"), ("qr", "Show saved QR"), ("payment-approve ID", "Owner approves payment"), ("payment-reject ID", "Owner rejects payment"), ("payment-log-setup #channel", "Set payment log channel")]),
    "moderation": ("🔨 Moderation", "Essential server moderation tools.", [("ban @user [reason]", "Ban member"), ("unban user_id", "Unban by ID"), ("kick @user [reason]", "Kick member"), ("timeout @user minutes [reason]", "Timeout member"), ("untimeout @user", "Remove timeout"), ("warn @user reason", "Warn member"), ("purge [amount]", "Delete up to 5000 messages")]),
    "protection": ("🛡️ Protection", "Configurable anti-spam and server protection.", [("antispam on/off", "Toggle anti-spam"), ("antilink on/off", "Toggle link filter"), ("antiraid on/off", "Toggle join-rate protection"), ("antibot on/off", "Toggle bot-join protection"), ("lockdown", "Lock text channels"), ("unlockdown", "Unlock text channels"), ("protection-logs #channel", "Set protection logs")]),
    "giveaways": ("🎁 Giveaways", "Create and manage server giveaways.", [("gstart minutes prize", "Start giveaway"), ("gend ID", "End giveaway"), ("greroll ID", "Pick a new winner"), ("glist", "List active giveaways"), ("gpause ID", "Pause giveaway"), ("gresume ID", "Resume giveaway"), ("gdelete ID", "Delete giveaway")]),
    "banner": ("🖼️ Banner System", "Set persistent custom banners for bot panels and messages.", [("banner welcome URL", "Set welcome banner"), ("banner goodbye URL", "Set goodbye banner"), ("banner verification URL", "Set verification banner"), ("banner ticket URL", "Set ticket banner"), ("banner help URL", "Set help banner"), ("banner remove TYPE", "Remove a banner"), ("banner list", "List saved banners")]),
    "ai": ("🤖 AI Chat & Roaster", "Infinite Manager AI chat and owner settings.", [("ai-chat-channel #channel", "Enable passive AI chat in a channel (owner only)"), ("ai-chat-channel", "Disable passive AI chat (owner only)"), ("ai-respect add @user", "Add user to respect list"), ("ai-respect remove @user", "Remove from respect list"), ("ai-respect list", "Show respect list"), ("ai-instruction text", "Set owner AI instruction")]),
    "aivoice": ("🎙️ AI Voice", "Voice channel controls and settings.", [("ai-join", "Join your voice channel"), ("ai-leave", "Leave voice channel"), ("ai-mute", "Pause AI voice"), ("ai-unmute", "Resume AI voice"), ("ai-voice [setting]", "Configure AI voice"), ("ai-status", "Show AI voice status")]),
    "admin": ("👑 Admin Tools", "Useful server and bot information tools.", [("serverinfo", "Show server information"), ("userinfo [@user]", "Show member information"), ("roleinfo @role", "Show role information"), ("channelinfo #channel", "Show channel information"), ("say text", "Send a bot message"), ("embed title | description", "Send a custom embed"), ("botstats", "Show bot statistics")]),
    "aiops": ("🧠 AI Operations Manager", "Staff task management and operations reporting.", [("ai-ops", "Operations dashboard"), ("daily-plan", "Show open work plan"), ("task-create @staff title", "Create a staff task"), ("task-assign ID @staff", "Assign a task"), ("task-list [status]", "List tasks"), ("task-complete ID", "Complete a task"), ("task-priority ID LEVEL", "Change task priority"), ("ops-report", "Operations summary"), ("ops-schedule HH:MM", "Save daily report time"), ("ops-settings", "View operations settings")]),
    "customers": ("👥 Customer Intelligence", "Staff-only customer service records and follow-ups.", [("customer-profile @user", "View customer profile"), ("customer-history @user", "View recorded history"), ("customer-search QUERY", "Search recorded customers"), ("customer-priority @user LEVEL", "Set customer priority"), ("customer-feedback @user STARS TEXT", "Record feedback"), ("customer-complaints @user TEXT", "Record a complaint"), ("customer-risk @user STATUS NOTE", "Record a staff risk review"), ("customer-stats", "Customer statistics"), ("customer-followup @user NOTE", "Record a follow-up"), ("customer-report @user", "Generate customer report")]),
}

@bot.command(name="help", aliases=["commands"])
async def help_command(ctx):
    e = make_embed("👑 INFINITEHOST-BOT | COMMAND CENTER",
                   "**Your All-in-One Discord Assistant**\n\nWelcome to InfiniteHost-Bot! 🚀 Manage your community, protect your server, support your members and access powerful tools — all in one place.\n\n**📚 Select a category below** to explore commands and features.\n\n`Prefix:` **" + PREFIX + "**\n`Categories:` **18**  •  `Commands:` **updated**")
    if bot.user:
        e.set_thumbnail(url=bot.user.display_avatar.url)
    help_banner = setting(ctx.guild.id, "help_banner") or os.getenv("HELP_BANNER_URL", "").strip()
    if help_banner:
        e.set_image(url=help_banner)
    await ctx.reply(embed=e, view=HelpView(), mention_author=False)

# ----------------------------- Ticket commands -----------------------------
@bot.command(name="ticket-setup")
@commands.has_guild_permissions(manage_guild=True)
async def ticket_setup(ctx, channel: discord.TextChannel):
    set_setting(ctx.guild.id, "ticket_panel_channel", str(channel.id))
    await ctx.reply("📝 Enter the ticket panel **title** in this channel. (Type `cancel` to stop.)")
    def setup_check(m):
        return m.author.id == ctx.author.id and m.channel.id == ctx.channel.id
    try:
        title_msg = await bot.wait_for("message", timeout=180, check=setup_check)
        if title_msg.content.strip().lower() == "cancel":
            return await ctx.send("Ticket setup cancelled.")
        title = title_msg.content.strip()[:256] or "🎟️ INFINITEHOST SUPPORT CENTER"
        await ctx.send("💬 Now enter the ticket panel **discussion/description**.")
        desc_msg = await bot.wait_for("message", timeout=180, check=setup_check)
        if desc_msg.content.strip().lower() == "cancel":
            return await ctx.send("Ticket setup cancelled.")
        description = desc_msg.content.strip()[:4000]
    except asyncio.TimeoutError:
        return await ctx.send("⌛ Ticket setup timed out. Run the command again.")
    if ctx.message.attachments and (ctx.message.attachments[0].content_type or "").startswith("image/"):
        set_setting(ctx.guild.id, "ticket_banner", ctx.message.attachments[0].url)
    e = make_embed(title, description + "\n\nOur team will assist you as soon as possible.")
    banner = setting(ctx.guild.id, "ticket_banner")
    if banner: e.set_image(url=banner)
    perms = channel.permissions_for(ctx.guild.me)
    missing = [name for name in ("view_channel", "send_messages", "embed_links", "read_message_history") if not getattr(perms, name)]
    if missing:
        return await ctx.reply("❌ Bot cannot send the ticket panel. Missing channel permissions: " + ", ".join(missing))
    try:
        await channel.send(embed=e, view=TicketPanelView())
    except discord.Forbidden:
        return await ctx.reply("❌ Discord denied sending the panel (50013). Check this channel's and its category's permission overwrites.")
    await ctx.reply(f"✅ Ticket panel posted in {channel.mention}.")

@bot.command(name="ticket-add")
@commands.has_permissions(manage_channels=True)
async def ticket_add(ctx, member: discord.Member):
    await ctx.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
    await ctx.reply(f"✅ Added {member.mention} to this ticket.")

@bot.command(name="ticket-remove")
@commands.has_permissions(manage_channels=True)
async def ticket_remove(ctx, member: discord.Member):
    await ctx.channel.set_permissions(member, overwrite=None)
    await ctx.reply(f"✅ Removed {member.mention} from this ticket.")

@bot.command(name="ticket-claim")
@commands.has_permissions(manage_channels=True)
async def ticket_claim(ctx):
    db("UPDATE tickets SET claimed_by=? WHERE channel_id=?", (ctx.author.id, ctx.channel.id))
    await ctx.reply(f"🙋 Ticket claimed by {ctx.author.mention}.")

@bot.command(name="ticket-rename")
@commands.has_permissions(manage_channels=True)
async def ticket_rename(ctx, *, name: str):
    await ctx.channel.edit(name=re.sub(r"[^a-z0-9-]", "-", name.lower())[:90])
    await ctx.reply("✅ Ticket channel renamed.")

@bot.command(name="ticket-close")
async def ticket_close(ctx):
    row = db("SELECT opener_id FROM tickets WHERE channel_id=?", (ctx.channel.id,), "one")
    if not row: return await send_error(ctx, "This is not a registered ticket channel.")
    if ctx.author.id != row["opener_id"] and not staff_or_admin(ctx.author): return await send_error(ctx, "Only the ticket owner or staff can close this ticket.")
    db("UPDATE tickets SET status='closed' WHERE channel_id=?", (ctx.channel.id,))
    try:
        opener = ctx.guild.get_member(row["opener_id"])
        if opener: await ctx.channel.set_permissions(opener, view_channel=True, send_messages=False, read_message_history=True)
    except discord.HTTPException:
        pass
    await ctx.reply("🔒 Ticket closed. Staff can still access the channel and transcript.")
    await ctx.channel.edit(name=f"closed-{ctx.channel.name}"[:95])

@bot.command(name="ticket-transcript")
@commands.has_permissions(manage_channels=True)
async def ticket_transcript(ctx):
    text = await build_transcript(ctx.channel)
    await ctx.reply("📄 Secure transcript:", file=discord.File(io.BytesIO(text.encode()), filename=f"transcript-{ctx.channel.id}.txt"))

# ----------------------------- Banner system -----------------------------
BANNER_TYPES = {"welcome", "goodbye", "verification", "ticket", "help"}

@bot.group(name="banner", invoke_without_command=True)
@commands.has_guild_permissions(manage_guild=True)
async def banner_group(ctx):
    await ctx.reply("Usage: `!banner <welcome|goodbye|verification|ticket|help> <image URL>` or `!banner remove <type>` / `!banner list`.")

def banner_setting_key(kind: str) -> str:
    return "verify_banner" if kind == "verification" else f"{kind}_banner"

@banner_group.command(name="list")
@commands.has_guild_permissions(manage_guild=True)
async def banner_list(ctx):
    rows = [(kind, setting(ctx.guild.id, banner_setting_key(kind))) for kind in sorted(BANNER_TYPES)]
    e = make_embed("🖼️ Saved Banners", "\n".join(f"**{k.title()}**: {v or 'Not set'}" for k, v in rows))
    await ctx.reply(embed=e)

@banner_group.command(name="remove")
@commands.has_guild_permissions(manage_guild=True)
async def banner_remove(ctx, kind: str):
    kind = kind.lower()
    if kind not in BANNER_TYPES:
        return await send_error(ctx, "Types: welcome, goodbye, verification, ticket, help")
    set_setting(ctx.guild.id, banner_setting_key(kind), "")
    await ctx.reply(f"🗑️ Removed {kind} banner.")

@banner_group.command(name="welcome")
@commands.has_guild_permissions(manage_guild=True)
async def banner_welcome(ctx, *, url: str): await save_banner(ctx, "welcome", url)

@banner_group.command(name="goodbye")
@commands.has_guild_permissions(manage_guild=True)
async def banner_goodbye(ctx, *, url: str): await save_banner(ctx, "goodbye", url)

@banner_group.command(name="verification")
@commands.has_guild_permissions(manage_guild=True)
async def banner_verification(ctx, *, url: str): await save_banner(ctx, "verification", url)

@banner_group.command(name="ticket")
@commands.has_guild_permissions(manage_guild=True)
async def banner_ticket(ctx, *, url: str): await save_banner(ctx, "ticket", url)

@banner_group.command(name="help")
@commands.has_guild_permissions(manage_guild=True)
async def banner_help(ctx, *, url: str): await save_banner(ctx, "help", url)

async def save_banner(ctx, kind: str, url: str):
    if not re.match(r"^https?://\S+$", url, re.I):
        return await send_error(ctx, "Please provide a valid HTTP/HTTPS image URL.")
    set_setting(ctx.guild.id, banner_setting_key(kind), url)
    await ctx.reply(f"✅ {kind.title()} banner saved.")

# ----------------------------- AI Chat -----------------------------
AI_KEYS = {"groq": os.getenv("GROQ_API_KEY", "").strip()}
AI_RESPECT_DEFAULT = "The owner and members on the server's respect list must be treated respectfully. Do not target protected characteristics, threaten, or encourage harm. For other users, a playful roast is allowed when they clearly engage in it."

def ai_is_respected(guild_id: int, user_id: int) -> bool:
    return user_id == OWNER_ID or db("SELECT 1 FROM ai_respect WHERE guild_id=? AND user_id=?", (guild_id, user_id), "one") is not None

async def call_groq(messages):
    key = AI_KEYS["groq"]
    if not key:
        raise RuntimeError("GROQ_API_KEY is not configured")

    payload = json.dumps({
        "model": "openai/gpt-oss-120b",
        "messages": messages,
        "temperature": 0.85,
        "max_tokens": 700
    })

    def request():
        import subprocess
        result = subprocess.run([
            "curl", "-sS",
            "-w", "\\n__HTTP_STATUS__%{http_code}",
            "https://api.groq.com/openai/v1/chat/completions",
            "-H", "Authorization: Bearer " + key,
            "-H", "Content-Type: application/json",
            "-H", "User-Agent: Mozilla/5.0",
            "--data-binary", payload,
            "--max-time", "40"
        ], capture_output=True, text=True, timeout=45)

        if result.returncode != 0:
            raise RuntimeError("Groq connection failed: " + result.stderr)

        output = result.stdout
        body, status = output.rsplit("\n__HTTP_STATUS__", 1)

        if int(status) != 200:
            raise RuntimeError("Groq HTTP " + status + ": " + body[:500])

        data = json.loads(body)
        return data["choices"][0]["message"]["content"]

    return await asyncio.to_thread(request)

async def ai_answer(guild_id, channel_id, user_id, display_name, prompt, is_respected):
    instruction=setting(guild_id,"ai_instruction","")
    system=("You are Infinite Manager, a male Indian Discord server AI manager. Speak natural Hindi, Hinglish and English. Be friendly, confident, witty, funny and sarcastic. Call the configured server owner Malik. Casual consensual roasts and slang are allowed, but never use hate speech, threats or attacks on protected characteristics. Treat the owner and respected users respectfully. Never claim an action succeeded unless the Discord API confirms it. If you cannot do something, politely explain why. "+AI_RESPECT_DEFAULT+" "+("This user is on the respect list: do not roast them." if is_respected else "Playful roast mode is enabled.")+" "+instruction)
    rows=db("SELECT role,content FROM ai_history WHERE guild_id=? AND channel_id=? AND user_id=? ORDER BY created_at DESC LIMIT 8",(guild_id,channel_id,user_id),"all")
    messages=[{"role":"system","content":system}]+[{"role":r["role"],"content":r["content"]} for r in reversed(rows)]+[{"role":"user","content":f"{display_name}: {prompt}"}]
    errors=[]
    for provider in (call_groq,):
        try:
            answer=await provider(messages)
            db("INSERT INTO ai_history(guild_id,channel_id,user_id,role,content,created_at) VALUES(?,?,?,?,?,?)",(guild_id,channel_id,user_id,"user",prompt,now_ts()))
            db("INSERT INTO ai_history(guild_id,channel_id,user_id,role,content,created_at) VALUES(?,?,?,?,?,?)",(guild_id,channel_id,user_id,"assistant",answer,now_ts()))
            db("DELETE FROM ai_history WHERE rowid IN (SELECT rowid FROM ai_history WHERE guild_id=? AND channel_id=? AND user_id=? ORDER BY created_at DESC LIMIT -1 OFFSET 16)",(guild_id,channel_id,user_id))
            return answer
        except Exception as ex: errors.append(str(ex))
    raise RuntimeError("AI providers unavailable: " + " | ".join(errors))

@bot.command(name="ai-respect")
@is_owner()
async def ai_respect(ctx, action: str, member: discord.Member = None):
    action=action.lower()
    if action=="list":
        rows=db("SELECT user_id FROM ai_respect WHERE guild_id=?",(ctx.guild.id,),"all")
        return await ctx.reply("Respect list: " + (", ".join(f"<@{r['user_id']}>" for r in rows) if rows else "empty"))
    if action not in {"add","remove"} or member is None:
        return await ctx.reply("Usage: `!ai-respect add @user`, `remove @user`, or `list`.")
    if action=="add": db("INSERT OR IGNORE INTO ai_respect(guild_id,user_id) VALUES(?,?)",(ctx.guild.id,member.id))
    else: db("DELETE FROM ai_respect WHERE guild_id=? AND user_id=?",(ctx.guild.id,member.id))
    await ctx.reply(f"✅ {member.mention} {'added to' if action=='add' else 'removed from'} AI respect list.")

@bot.command(name="ai-chat-channel")
@is_owner()
async def ai_chat_channel(ctx, channel: discord.TextChannel = None):
    if channel is None:
        set_setting(ctx.guild.id, "ai_chat_channel", "")
        return await ctx.reply("✅ Passive AI chat disabled.")
    set_setting(ctx.guild.id, "ai_chat_channel", str(channel.id))
    await ctx.reply(f"✅ Infinite Manager ab {channel.mention} mein normal messages ka reply karega.")

@bot.command(name="ai-instruction")
@is_owner()
async def ai_instruction(ctx, *, text: str):
    set_setting(ctx.guild.id,"ai_instruction",text[:1500])
    await ctx.reply("✅ Owner AI instruction updated.")

# ----------------------------- AI Voice controls -----------------------------

class ShriyaVoiceSink(voice_recv.AudioSink):
    def __init__(self, loop, guild, text_channel_id):
        super().__init__()
        self.loop = loop
        self.guild = guild
        self.text_channel_id = text_channel_id
        self.buffers = {}
        self.silence = {}
        self.last_flush = {}
        import threading
        self.lock = threading.Lock()
        self.seen_users = set()

    def wants_opus(self):
        return False

    def write(self, user, data):
        if user is None or getattr(user, "bot", False):
            return

        # Prevent Shriya from hearing and transcribing her own TTS playback.
        vc = self.guild.voice_client
        if vc and vc.is_playing():
            uid = user.id
            with self.lock:
                self.buffers.pop(uid, None)
                self.silence.pop(uid, None)
                self.last_flush.pop(uid, None)
            return

        pcm = getattr(data, "pcm", b"")
        if not pcm:
            return

        import array
        samples = array.array("h")
        try:
            samples.frombytes(pcm[:len(pcm) - (len(pcm) % 2)])
        except Exception:
            return

        if not samples:
            return

        rms = (sum(x * x for x in samples[::4]) / max(1, len(samples[::4]))) ** 0.5
        uid = user.id
        if uid not in self.seen_users:
            self.seen_users.add(uid)
            log.info("SHRIYA AUDIO RECEIVED from %s (%s)", user, uid)
        ready = None

        with self.lock:
            if rms > 1200:
                self.buffers.setdefault(uid, [user, bytearray()])
                self.buffers[uid][1].extend(pcm)
                self.silence[uid] = 0
                self.last_flush[uid] = time.monotonic()
            elif uid in self.buffers:
                self.buffers[uid][1].extend(pcm)
                self.silence[uid] = self.silence.get(uid, 0) + 1

            if uid in self.buffers:
                buf = self.buffers[uid][1]
                if self.silence.get(uid, 0) >= 35 or len(buf) >= 720000:
                    if len(buf) >= 48000:
                        ready = (self.buffers[uid][0], bytes(buf))
                    self.buffers.pop(uid, None)
                    self.silence.pop(uid, None)
                    self.last_flush.pop(uid, None)

        if ready:
            log.info("SHRIYA SPEECH BUFFER READY from %s (%s bytes)", ready[0], len(ready[1]))
            try:
                asyncio.run_coroutine_threadsafe(
                    shriya_process_speech(
                        self.guild, self.text_channel_id, ready[0], ready[1]
                    ),
                    self.loop
                )
            except Exception:
                log.exception("Shriya voice callback failed")

    def cleanup(self):
        self.buffers.clear()
        self.silence.clear()


async def shriya_transcribe(pcm):
    import io
    import wave
    import aiohttp

    key = AI_KEYS.get("groq", "")
    if not key:
        raise RuntimeError("GROQ_API_KEY missing")

    wav_data = io.BytesIO()
    with wave.open(wav_data, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(pcm)

    log.info("SHRIYA: Sending %s bytes audio to Groq Whisper", len(pcm))
    form = aiohttp.FormData()
    form.add_field(
        "file", wav_data.getvalue(),
        filename="voice.wav", content_type="audio/wav"
    )
    form.add_field("model", "whisper-large-v3-turbo")
    form.add_field("language", "hi")
    form.add_field(
        "prompt",
        "The speaker uses Hindi, Hinglish and English. "
        "Transcribe the actual spoken words accurately. "
        "Common words include Shriya, Shreya, InfiniteHost, Discord."
    )
    form.add_field("response_format", "json")

    timeout = aiohttp.ClientTimeout(total=45)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": "Bearer " + key},
            data=form
        ) as response:
            result = await response.json(content_type=None)
            if response.status != 200:
                raise RuntimeError(
                    f"Groq Whisper HTTP {response.status}: {str(result)[:300]}"
                )
            transcript = str(result.get("text", "")).strip()
            log.info("SHRIYA TRANSCRIPT: %s", transcript[:500] if transcript else "<EMPTY>")
            return transcript


async def shriya_speak(guild, text):
    import tempfile
    import os
    import edge_tts

    if setting(guild.id, "ai_voice_muted", "0") == "1":
        return

    vc = guild.voice_client
    if not vc or not vc.is_connected():
        return

    path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            path = f.name

        tts = edge_tts.Communicate(
            text[:1200],
            voice="hi-IN-SwaraNeural",
            rate="+5%",
            volume="+0%"
        )
        await tts.save(path)

        if not vc.is_connected() or vc.is_playing():
            return

        done = asyncio.Event()
        def finished(error):
            if error:
                log.error("Shriya audio playback error: %s", error)
            try:
                self_loop.call_soon_threadsafe(done.set)
            except Exception:
                pass

        self_loop = asyncio.get_running_loop()
        vc.play(discord.FFmpegPCMAudio(path), after=finished)
        await asyncio.wait_for(done.wait(), timeout=90)
    finally:
        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass


async def shriya_process_speech(guild, text_channel_id, user, pcm):
    try:
        log.info("SHRIYA PROCESS START: user=%s audio=%s bytes", user, len(pcm))
        transcript = await shriya_transcribe(pcm)
        if not transcript:
            log.warning("SHRIYA: Whisper returned empty transcript")
            return

        import re
        wake = re.search(
            r"\b(shriya|shreya|shरिया|shriyaa)\b|श्रिया|श्रीया",
            transcript,
            re.IGNORECASE
        )
        if not wake:
            log.info("SHRIYA: Wake word not detected; ignoring transcript")
            return

        prompt = re.sub(
            r"\b(shriya|shreya|shरिया|shriyaa)\b|श्रिया|श्रीया",
            "", transcript, flags=re.IGNORECASE
        ).strip(" ,.!?")

        if not prompt:
            prompt = "Haan bolo, kya hua?"

        log.info("SHRIYA: Wake word detected. Asking Groq AI.")
        answer = await ai_answer(
            guild.id,
            text_channel_id,
            user.id,
            getattr(user, "display_name", user.name),
            prompt,
            ai_is_respected(guild.id, user.id)
        )

        channel = guild.get_channel(text_channel_id)
        if channel:
            try:
                await channel.send(
                    f"🎙️ **{user.display_name}:** {transcript[:500]}\n"
                    f"💬 **Shriya:** {answer[:1500]}"
                )
            except Exception:
                log.exception("Shriya text reply failed")

        log.info("SHRIYA: AI answered: %s", answer[:300])
        await shriya_speak(guild, answer)
        log.info("SHRIYA: TTS playback function completed")

    except Exception:
        log.exception("Shriya voice processing failed")



@bot.command(name="ai-join")
async def ai_join(ctx):
    if not ctx.author.voice or not ctx.author.voice.channel:
        return await send_error(ctx, "Pehle voice channel join karo.")

    channel = ctx.author.voice.channel
    vc = ctx.guild.voice_client

    if vc and isinstance(vc, voice_recv.VoiceRecvClient) and vc.is_connected():
        if vc.channel.id != channel.id:
            await vc.move_to(channel)
    else:
        if vc is not None:
            try:
                playing = vc.is_playing()
            except Exception:
                playing = False

            if playing:
                return await send_error(
                    ctx, "Music chal raha hai. Pehle music stop karo."
                )

            try:
                await vc.disconnect(force=True)
            except Exception:
                pass

            for _ in range(30):
                await asyncio.sleep(0.2)
                if ctx.guild.voice_client is None:
                    break

            if ctx.guild.voice_client is not None:
                return await send_error(
                    ctx, "Purana voice connection clear nahi hua. !ai-join dobara try karo."
                )

        vc = await channel.connect(
            cls=voice_recv.VoiceRecvClient,
            self_deaf=False
        )

    set_setting(ctx.guild.id, "ai_voice_active", "1")
    set_setting(ctx.guild.id, "ai_voice_muted", "0")
    set_setting(ctx.guild.id, "ai_voice_text_channel", str(ctx.channel.id))

    if vc.is_listening():
        vc.stop_listening()

    sink = ShriyaVoiceSink(
        asyncio.get_running_loop(), ctx.guild, ctx.channel.id
    )
    vc.listen(sink)

    await ctx.reply(
        "🎀 **Shriya online hai!** Mujhe bulane ke liye "
        "**Shriya** bolkar apni baat kaho."
    )

@bot.command(name="ai-leave")
async def ai_leave(ctx):
    vc = ctx.guild.voice_client
    if vc:
        try:
            if isinstance(vc, voice_recv.VoiceRecvClient) and vc.is_listening():
                vc.stop_listening()
        except Exception:
            pass
        await vc.disconnect(force=True)

    set_setting(ctx.guild.id, "ai_voice_active", "0")
    await ctx.reply("👋 Shriya VC se leave kar gayi.")


@bot.command(name="ai-mute")
async def ai_mute(ctx):
    set_setting(ctx.guild.id,"ai_voice_muted","1")
    await ctx.reply("🔇 AI voice paused.")

@bot.command(name="ai-unmute")
async def ai_unmute(ctx):
    set_setting(ctx.guild.id,"ai_voice_muted","0")
    await ctx.reply("🔊 AI voice resumed.")

@bot.command(name="ai-voice")
async def ai_voice(ctx, setting_name: str = "show", *, value: str = ""):
    allowed={"language","speed","volume","personality","voice"}
    if setting_name.lower()=="show":
        vals={k:setting(ctx.guild.id,f"ai_voice_{k}",d) for k,d in {"language":"Hinglish","speed":"1.0","volume":"1.0","personality":"Funny","voice":"male"}.items()}
        return await ctx.reply(embed=make_embed("🎙️ AI Voice Settings", "\n".join(f"**{k.title()}:** {v}" for k,v in vals.items())))
    if setting_name.lower() not in allowed or not value: return await ctx.reply("Usage: `!ai-voice language Hinglish`, `speed 1.0`, `volume 1.0`, `personality Funny`, `voice male`.")
    if setting_name.lower() in {"speed","volume"}:
        try: n=float(value)
        except ValueError:return await send_error(ctx,"Speed/volume must be a number.")
        if not (0.5<=n<=2.0):return await send_error(ctx,"Value must be between 0.5 and 2.0.")
    set_setting(ctx.guild.id,f"ai_voice_{setting_name.lower()}",value[:30])
    await ctx.reply(f"✅ AI voice {setting_name} set to `{value}`. (Voice output requires TTS support.)")

@bot.command(name="ai-status")
async def ai_status(ctx):
    vc=ctx.guild.voice_client
    desc=f"Connected: **{'Yes' if vc and vc.is_connected() else 'No'}**\nListening: **Not configured in this build**\nMuted: **{setting(ctx.guild.id,'ai_voice_muted','0')=='1'}**\nGroq key: **{'Configured' if AI_KEYS['groq'] else 'Missing'}**\nProvider: **Groq**\nModel: **openai/gpt-oss-120b**\nRoast Mode: **Enabled**"
    await ctx.reply(embed=make_embed("🎙️ AI Status",desc))

# ----------------------------- Verification commands -----------------------------
@bot.command(name="verify-setup")
@commands.has_guild_permissions(manage_guild=True)
async def verify_setup(ctx, channel: discord.TextChannel):
    set_setting(ctx.guild.id, "verify_channel", str(channel.id))
    if ctx.message.attachments and (ctx.message.attachments[0].content_type or "").startswith("image/"):
        set_setting(ctx.guild.id, "verify_banner", ctx.message.attachments[0].url)
    e = make_embed("🛡️ INFINITEHOST VERIFICATION", setting(ctx.guild.id, "verify_message", "Welcome! Click Verify Now to unlock the server."))
    banner = setting(ctx.guild.id, "verify_banner")
    if banner: e.set_image(url=banner)
    await channel.send(embed=e, view=VerifyView())
    await ctx.reply(f"✅ Verification panel posted in {channel.mention}.")

@bot.command(name="verify")
async def verify_command(ctx):
    role_id = setting(ctx.guild.id, "verified_role")
    role = ctx.guild.get_role(int(role_id)) if role_id and role_id.isdigit() else None
    if not role: return await send_error(ctx, "Verified role is not configured. Use `!verify-role @role` first.")
    await ctx.author.add_roles(role, reason="Self verification")
    await ctx.reply("✅ You are verified!")
    await send_named_log(ctx.guild, "verify_log", make_embed("✅ Member Verified", f"{ctx.author.mention} completed verification using the command."))

@bot.command(name="verify-role")
@commands.has_guild_permissions(manage_guild=True)
async def verify_role(ctx, role: discord.Role):
    set_setting(ctx.guild.id, "verified_role", str(role.id))
    await ctx.reply(f"✅ Verified role set to {role.mention}.")

@bot.command(name="verify-message")
@commands.has_guild_permissions(manage_guild=True)
async def verify_message(ctx, *, message: str):
    set_setting(ctx.guild.id, "verify_message", message[:1500])
    await ctx.reply("✅ Verification panel message saved. Run `!verify-setup #channel` to post an updated panel.")

@bot.command(name="verify-log")
@commands.has_guild_permissions(manage_guild=True)
async def verify_log(ctx, channel: discord.TextChannel):
    set_setting(ctx.guild.id, "verify_log", str(channel.id))
    await ctx.reply(f"✅ Verification log channel set to {channel.mention}.")

@bot.command(name="verify-bypass")
@commands.has_guild_permissions(manage_guild=True)
async def verify_bypass(ctx, member: discord.Member):
    role_id = setting(ctx.guild.id, "verified_role")
    role = ctx.guild.get_role(int(role_id)) if role_id and role_id.isdigit() else None
    if not role: return await send_error(ctx, "Set a verified role first using `!verify-role @role`.")
    await member.add_roles(role, reason=f"Verification bypass by {ctx.author}")
    await ctx.reply(f"✅ {member.mention} has been verified by staff.")
    await send_named_log(ctx.guild, "verify_log", make_embed("🛡️ Verification Bypass", f"{member.mention} was verified by {ctx.author.mention}."))

@bot.command(name="verify-reset")
@commands.has_guild_permissions(manage_guild=True)
async def verify_reset(ctx, member: discord.Member):
    role_id = setting(ctx.guild.id, "verified_role")
    role = ctx.guild.get_role(int(role_id)) if role_id and role_id.isdigit() else None
    if role and role in member.roles: await member.remove_roles(role, reason="Verification reset")
    await ctx.reply(f"♻️ Verification reset for {member.mention}.")
    await send_named_log(ctx.guild, "verify_log", make_embed("♻️ Verification Reset", f"Verification was reset for {member.mention} by {ctx.author.mention}."))

# ----------------------------- Welcome / Goodbye -----------------------------
def render_member_text(template: str, member: discord.Member) -> str:
    return template.replace("{user}", member.mention).replace("{username}", member.name).replace("{server}", member.guild.name).replace("{member_count}", str(member.guild.member_count or 0))

async def post_member_message(member: discord.Member, kind: str, preview: bool = False):
    channel_key = "welcome_channel" if kind == "welcome" else "goodbye_channel"
    channel = await get_text_channel(member.guild, channel_key)
    if not channel: return
    default = "🎉 Welcome {user} to **{server}**! You are member **#{member_count}**." if kind == "welcome" else "👋 **{username}** has left **{server}**. We now have **{member_count}** members."
    template = setting(member.guild.id, f"{kind}_message", default)
    e = make_embed("👋 Welcome to InfiniteHost!" if kind == "welcome" else "💔 Member Left", render_member_text(template, member))
    e.set_thumbnail(url=member.display_avatar.url)
    banner = setting(member.guild.id, f"{kind}_banner")
    if banner: e.set_image(url=banner)
    await channel.send(embed=e)

@bot.command(name="welcome-setup")
@commands.has_guild_permissions(manage_guild=True)
async def welcome_setup(ctx, channel: discord.TextChannel):
    set_setting(ctx.guild.id, "welcome_channel", str(channel.id))
    if ctx.message.attachments and (ctx.message.attachments[0].content_type or "").startswith("image/"):
        set_setting(ctx.guild.id, "welcome_banner", ctx.message.attachments[0].url)
    await ctx.reply(f"✅ Welcome channel set to {channel.mention}.")

@bot.command(name="welcome-test")
@commands.has_guild_permissions(manage_guild=True)
async def welcome_test(ctx):
    await post_member_message(ctx.author, "welcome")
    await ctx.reply("✅ Welcome preview sent.")

@bot.command(name="welcome-message")
@commands.has_guild_permissions(manage_guild=True)
async def welcome_message(ctx, *, message: str):
    set_setting(ctx.guild.id, "welcome_message", message[:1500])
    await ctx.reply("✅ Welcome message saved. Variables: `{user}`, `{username}`, `{server}`, `{member_count}`.")

@bot.command(name="welcome-image")
@commands.has_guild_permissions(manage_guild=True)
async def welcome_image(ctx, url: Optional[str] = None):
    url = ctx.message.attachments[0].url if ctx.message.attachments else url
    if not url or not url.startswith(("https://", "http://")): return await send_error(ctx, "Attach an image or provide a valid image URL.")
    set_setting(ctx.guild.id, "welcome_banner", url)
    await ctx.reply("✅ Welcome banner saved.")

@bot.command(name="goodbye-setup")
@commands.has_guild_permissions(manage_guild=True)
async def goodbye_setup(ctx, channel: discord.TextChannel):
    set_setting(ctx.guild.id, "goodbye_channel", str(channel.id))
    if ctx.message.attachments and (ctx.message.attachments[0].content_type or "").startswith("image/"):
        set_setting(ctx.guild.id, "goodbye_banner", ctx.message.attachments[0].url)
    await ctx.reply(f"✅ Goodbye channel set to {channel.mention}.")

@bot.command(name="goodbye-test")
@commands.has_guild_permissions(manage_guild=True)
async def goodbye_test(ctx):
    await post_member_message(ctx.author, "goodbye")
    await ctx.reply("✅ Goodbye preview sent.")

@bot.command(name="goodbye-message")
@commands.has_guild_permissions(manage_guild=True)
async def goodbye_message(ctx, *, message: str):
    set_setting(ctx.guild.id, "goodbye_message", message[:1500])
    await ctx.reply("✅ Goodbye message saved. Variables: `{user}`, `{username}`, `{server}`, `{member_count}`.")

# ----------------------------- Reviews -----------------------------
@bot.command(name="review-setup")
@commands.has_guild_permissions(manage_guild=True)
async def review_setup(ctx, channel: discord.TextChannel):
    set_setting(ctx.guild.id, "review_channel", str(channel.id))
    await ctx.reply(f"⭐ Review channel set to {channel.mention}. Members can use `!review 5 Your comment`. Review edits/deletes/replies update the posted review where the original message is still available.")

@bot.command(name="review")
async def review(ctx, stars: int, *, comment: str):
    if not 1 <= stars <= 5: return await send_error(ctx, "Rating must be between 1 and 5 stars. Example: `!review 5 Excellent support!`")
    if len(comment) > 1000: return await send_error(ctx, "Review comment must be 1000 characters or fewer.")
    rid = db("INSERT INTO reviews(guild_id,user_id,stars,comment,created_at) VALUES(?,?,?,?,?)", (ctx.guild.id, ctx.author.id, stars, comment, now_ts()))
    channel = await get_text_channel(ctx.guild, "review_channel")
    e = make_embed(f"⭐ Customer Review #{rid}", f"**Rating:** {'⭐' * stars}\n**Customer:** {ctx.author.mention}\n\n**Review**\n{comment}")
    e.set_thumbnail(url=ctx.author.display_avatar.url)
    if channel:
        posted = await channel.send(embed=e)
        db("UPDATE reviews SET channel_id=?,message_id=? WHERE id=?", (channel.id, posted.id, rid))
    await ctx.reply(f"✅ Your review has been saved. Review ID: **#{rid}**.")

@bot.command(name="review-edit")
async def review_edit(ctx, review_id: int, stars: int, *, comment: str):
    row = db("SELECT * FROM reviews WHERE id=? AND guild_id=?", (review_id, ctx.guild.id), "one")
    if not row or row["user_id"] != ctx.author.id: return await send_error(ctx, "You can only edit your own review.")
    if not 1 <= stars <= 5: return await send_error(ctx, "Rating must be 1–5.")
    db("UPDATE reviews SET stars=?,comment=? WHERE id=?", (stars, comment[:1000], review_id))
    if row["channel_id"] and row["message_id"]:
        ch = ctx.guild.get_channel(row["channel_id"])
        if ch:
            try:
                msg = await ch.fetch_message(row["message_id"])
                e = make_embed(f"⭐ Customer Review #{review_id}", f"**Rating:** {'⭐' * stars}\n**Customer:** <@{row['user_id']}>\n\n**Review**\n{comment[:1000]}")
                await msg.edit(embed=e)
            except discord.HTTPException: pass
    await ctx.reply(f"✅ Review #{review_id} updated.")

@bot.command(name="review-delete")
async def review_delete(ctx, review_id: int):
    row = db("SELECT * FROM reviews WHERE id=? AND guild_id=?", (review_id, ctx.guild.id), "one")
    if not row or (row["user_id"] != ctx.author.id and not staff_or_admin(ctx.author)): return await send_error(ctx, "Review not found or you do not have permission.")
    if row["channel_id"] and row["message_id"]:
        ch = ctx.guild.get_channel(row["channel_id"])
        if ch:
            try:
                msg = await ch.fetch_message(row["message_id"])
                await msg.delete()
            except discord.HTTPException: pass
    db("DELETE FROM reviews WHERE id=?", (review_id,))
    await ctx.reply(f"🗑️ Review #{review_id} deleted.")

@bot.command(name="review-list")
async def review_list(ctx):
    rows = db("SELECT id,user_id,stars,comment FROM reviews WHERE guild_id=? ORDER BY id DESC LIMIT 10", (ctx.guild.id,), "all")
    if not rows: return await ctx.reply("No reviews yet.")
    e = make_embed("⭐ Recent Reviews")
    for r in rows: e.add_field(name=f"#{r['id']} • {'⭐' * r['stars']} • <@{r['user_id']}>", value=r["comment"][:250], inline=False)
    await ctx.reply(embed=e)

@bot.command(name="review-stats")
async def review_stats(ctx):
    row = db("SELECT COUNT(*) AS total, AVG(stars) AS avg FROM reviews WHERE guild_id=?", (ctx.guild.id,), "one")
    avg = row["avg"] or 0
    await ctx.reply(embed=make_embed("📊 Review Statistics", f"**Total reviews:** {row['total']}\n**Average rating:** {avg:.2f}/5 {'⭐' * round(avg)}"))

@bot.command(name="review-reply")
@commands.has_guild_permissions(manage_guild=True)
async def review_reply(ctx, review_id: int, *, reply: str):
    row = db("SELECT * FROM reviews WHERE id=? AND guild_id=?", (review_id, ctx.guild.id), "one")
    if not row: return await send_error(ctx, "Review not found.")
    db("UPDATE reviews SET reply=? WHERE id=?", (reply[:1000], review_id))
    if row["channel_id"] and row["message_id"]:
        ch = ctx.guild.get_channel(row["channel_id"])
        if ch:
            try:
                msg = await ch.fetch_message(row["message_id"])
                e = msg.embeds[0] if msg.embeds else make_embed(f"⭐ Customer Review #{review_id}")
                e.add_field(name="💬 Official Reply", value=reply[:1000], inline=False)
                await msg.edit(embed=e)
            except discord.HTTPException: pass
    await ctx.reply(f"💬 Reply saved for review #{review_id}.")

# ----------------------------- Economy & Shop -----------------------------
@bot.command(name="balance", aliases=["bal"])
async def balance(ctx, member: Optional[discord.Member] = None):
    member = member or ctx.author
    r = ensure_economy(ctx.guild.id, member.id)
    await ctx.reply(embed=make_embed(f"🪙 {member.display_name}'s Wallet", f"**Wallet:** {r['wallet']:,} coins\n**Bank:** {r['bank']:,} coins\n**Total:** {r['wallet'] + r['bank']:,} coins"))

@bot.command(name="daily")
async def daily(ctx):
    r = ensure_economy(ctx.guild.id, ctx.author.id)
    if now_ts() - r["daily_at"] < 86400: return await send_error(ctx, f"Your next daily reward is available in **{format_duration(86400 - (now_ts()-r['daily_at']))}**.")
    amount = random.randint(100, 250)
    db("UPDATE economy SET wallet=wallet+?,daily_at=? WHERE guild_id=? AND user_id=?", (amount, now_ts(), ctx.guild.id, ctx.author.id))
    await ctx.reply(f"🎁 You claimed **{amount} coins**! Come back in 24 hours.")

@bot.command(name="work")
async def work(ctx):
    amount = random.randint(30, 120)
    ensure_economy(ctx.guild.id, ctx.author.id)
    db("UPDATE economy SET wallet=wallet+? WHERE guild_id=? AND user_id=?", (amount, ctx.guild.id, ctx.author.id))
    await ctx.reply(f"💼 You completed a task and earned **{amount} coins**!")

@bot.command(name="deposit")
async def deposit(ctx, amount: str):
    r = ensure_economy(ctx.guild.id, ctx.author.id)
    value = r["wallet"] if amount.lower() == "all" else int(amount)
    if value <= 0 or value > r["wallet"]: return await send_error(ctx, "Invalid amount or insufficient wallet balance.")
    db("UPDATE economy SET wallet=wallet-?,bank=bank+? WHERE guild_id=? AND user_id=?", (value, value, ctx.guild.id, ctx.author.id))
    await ctx.reply(f"🏦 Deposited **{value:,} coins** into your bank.")

@bot.group(name="shop", invoke_without_command=True)
async def shop(ctx, action: Optional[str] = None, *, rest: str = ""):
    if action and action.isdigit():
        item = db("SELECT * FROM shop_items WHERE id=? AND guild_id=?", (int(action), ctx.guild.id), "one")
        if not item: return await send_error(ctx, "Product not found.")
        r = ensure_economy(ctx.guild.id, ctx.author.id)
        if item["stock"] == 0: return await send_error(ctx, "This product is out of stock.")
        if r["wallet"] < item["price"]: return await send_error(ctx, "Not enough coins.")
        db("UPDATE economy SET wallet=wallet-? WHERE guild_id=? AND user_id=?", (item["price"], ctx.guild.id, ctx.author.id))
        if item["stock"] > 0: db("UPDATE shop_items SET stock=stock-1 WHERE id=?", (item["id"],))
        return await ctx.reply(embed=make_embed("🛒 Purchase Request Recorded", f"You purchased **{item['name']}** for **{item['price']} coins**.\nA staff member must fulfil this digital product. No account or code is automatically delivered."))
    rows = db("SELECT * FROM shop_items WHERE guild_id=? ORDER BY id", (ctx.guild.id,), "all")
    e = make_embed("🛒 INFINITEHOST DIGITAL SHOP", "Browse the available catalogue. Use `!shop <ID>` to purchase with server coins.\nStaff can manage products using `!shop add/remove/stock`.")
    if rows:
        for r in rows: e.add_field(name=f"#{r['id']} • {r['name']} • {r['price']} coins", value=f"{r['description'] or 'Digital product'} | Stock: {'Unlimited' if r['stock'] < 0 else r['stock']}", inline=False)
    else: e.description += "\n\nNo products yet. Admin: `!shop add Minecraft Account 500` or `!shop add Xbox Code 300`."
    await ctx.reply(embed=e)

@shop.command(name="add")
@commands.has_guild_permissions(manage_guild=True)
async def shop_add(ctx, name: str, price: int, stock: int = -1, *, description: str = "Digital product"):
    if price < 0: return await send_error(ctx, "Price cannot be negative.")
    item_id = db("INSERT INTO shop_items(guild_id,name,price,stock,description) VALUES(?,?,?,?,?)", (ctx.guild.id, name, price, stock, description))
    await ctx.reply(f"✅ Added shop item **#{item_id} {name}** for **{price} coins**.")

@shop.command(name="remove")
@commands.has_guild_permissions(manage_guild=True)
async def shop_remove(ctx, item_id: int):
    db("DELETE FROM shop_items WHERE id=? AND guild_id=?", (item_id, ctx.guild.id))
    await ctx.reply(f"🗑️ Shop item #{item_id} removed if it existed.")

@shop.command(name="edit")
@is_owner()
async def shop_edit(ctx, item_id: int, price: Optional[int] = None, stock: Optional[int] = None, *, details: str = ""):
    item = db("SELECT * FROM shop_items WHERE id=? AND guild_id=?", (item_id, ctx.guild.id), "one")
    if not item:
        return await send_error(ctx, "Shop item not found.")
    if price is not None and price < 0:
        return await send_error(ctx, "Price cannot be negative.")
    if stock is not None and stock < -1:
        return await send_error(ctx, "Stock must be -1 (unlimited) or zero and above.")
    name = item["name"]
    description = item["description"]
    if details:
        parts = details.split("|", 1)
        name = parts[0].strip() or name
        if len(parts) > 1:
            description = parts[1].strip() or description
    db("UPDATE shop_items SET name=?,price=?,stock=?,description=? WHERE id=? AND guild_id=?",
       (name, price if price is not None else item["price"],
        stock if stock is not None else item["stock"], description, item_id, ctx.guild.id))
    await ctx.reply(f"✅ Updated shop item **#{item_id}**: **{name}**.")

@shop.command(name="stock")
@commands.has_guild_permissions(manage_guild=True)
async def shop_stock(ctx, item_id: int, stock: int):
    db("UPDATE shop_items SET stock=? WHERE id=? AND guild_id=?", (stock, item_id, ctx.guild.id))
    await ctx.reply(f"✅ Stock updated for item #{item_id}.")

@bot.command(name="transfer")
async def transfer(ctx, member: discord.Member, amount: int):
    if member.bot or member.id == ctx.author.id or amount <= 0: return await send_error(ctx, "Choose another member and a positive amount.")
    sender = ensure_economy(ctx.guild.id, ctx.author.id)
    ensure_economy(ctx.guild.id, member.id)
    if sender["wallet"] < amount: return await send_error(ctx, "Insufficient wallet balance.")
    db("UPDATE economy SET wallet=wallet-? WHERE guild_id=? AND user_id=?", (amount, ctx.guild.id, ctx.author.id))
    db("UPDATE economy SET wallet=wallet+? WHERE guild_id=? AND user_id=?", (amount, ctx.guild.id, member.id))
    await ctx.reply(f"💸 {ctx.author.mention} transferred **{amount:,} coins** to {member.mention}.")

@bot.command(name="leaderboard", aliases=["richest"])
async def economy_leaderboard(ctx):
    rows = db("SELECT user_id,wallet+bank AS total FROM economy WHERE guild_id=? ORDER BY total DESC LIMIT 10", (ctx.guild.id,), "all")
    e = make_embed("🏆 Economy Leaderboard")
    for i, r in enumerate(rows, 1): e.add_field(name=f"#{i} • <@{r['user_id']}>", value=f"{r['total']:,} coins", inline=False)
    await ctx.reply(embed=e)

# ----------------------------- Leveling -----------------------------
@bot.command(name="rank")
async def rank(ctx, member: Optional[discord.Member] = None):
    member = member or ctx.author
    r = ensure_level(ctx.guild.id, member.id)
    needed = (r["level"] + 1) * 100
    e = make_embed(f"📈 {member.display_name}'s Rank", f"**Level:** {r['level']}\n**XP:** {r['xp']}/{needed}\n**Progress:** {r['xp'] % 100}/100 XP")
    e.set_thumbnail(url=member.display_avatar.url)
    await ctx.reply(embed=e)

@bot.command(name="level-channel-setup")
@commands.has_guild_permissions(manage_guild=True)
async def level_channel_setup(ctx, channel: discord.TextChannel):
    set_setting(ctx.guild.id, "level_channel", str(channel.id))
    await ctx.reply(f"✅ Level-up notifications will be sent to {channel.mention}.")

@bot.command(name="level-role")
@commands.has_guild_permissions(manage_guild=True)
async def level_role(ctx, level: int, role: discord.Role):
    if level < 1: return await send_error(ctx, "Level must be at least 1.")
    set_setting(ctx.guild.id, f"level_role_{level}", str(role.id))
    await ctx.reply(f"🎁 Reward set: level **{level}** → {role.mention}.")

@bot.command(name="level-xp")
@commands.has_guild_permissions(manage_guild=True)
async def level_xp(ctx, amount: int):
    if not 1 <= amount <= 100: return await send_error(ctx, "XP per message must be between 1 and 100.")
    set_setting(ctx.guild.id, "xp_per_message", str(amount))
    await ctx.reply(f"✅ Members now earn {amount} XP per eligible message.")

@bot.command(name="level-reset")
@commands.has_guild_permissions(manage_guild=True)
async def level_reset(ctx, member: discord.Member):
    db("DELETE FROM levels WHERE guild_id=? AND user_id=?", (ctx.guild.id, member.id))
    await ctx.reply(f"♻️ Reset XP for {member.mention}.")

@bot.command(name="level-leaderboard")
async def level_leaderboard(ctx):
    rows = db("SELECT user_id,level,xp FROM levels WHERE guild_id=? ORDER BY level DESC,xp DESC LIMIT 10", (ctx.guild.id,), "all")
    e = make_embed("🏆 Level Leaderboard")
    for i, r in enumerate(rows, 1): e.add_field(name=f"#{i} • <@{r['user_id']}>", value=f"Level {r['level']} • {r['xp']} XP", inline=False)
    await ctx.reply(embed=e)

@bot.command(name="level-message")
@commands.has_guild_permissions(manage_guild=True)
async def level_message(ctx, *, message: str):
    set_setting(ctx.guild.id, "level_message", message[:1000])
    await ctx.reply("✅ Level-up message saved. Variables: `{user}`, `{level}`.")

# ----------------------------- Invites -----------------------------
invite_cache: dict[int, dict[str, int]] = {}

@bot.command(name="invite-setup")
@commands.has_guild_permissions(manage_guild=True)
async def invite_setup(ctx):
    try:
        invites = await ctx.guild.invites()
        invite_cache[ctx.guild.id] = {i.code: i.uses or 0 for i in invites}
        set_setting(ctx.guild.id, "invite_tracking", "1")
        await ctx.reply("✅ Invite tracking initialized. I need Manage Server permission to read invite usage.")
    except discord.Forbidden:
        await send_error(ctx, "I need the Manage Server permission to track invites.")

@bot.command(name="invites")
async def invites_cmd(ctx, member: Optional[discord.Member] = None):
    member = member or ctx.author
    r = db("SELECT uses,bonus FROM invite_counts WHERE guild_id=? AND user_id=?", (ctx.guild.id, member.id), "one")
    uses, bonus = (r["uses"], r["bonus"]) if r else (0, 0)
    await ctx.reply(embed=make_embed("💌 Invite Statistics", f"**Member:** {member.mention}\n**Tracked joins:** {uses}\n**Bonus invites:** {bonus}\n**Total:** {uses + bonus}"))

@bot.command(name="invite-leaderboard")
async def invite_leaderboard(ctx):
    rows = db("SELECT user_id,uses+bonus AS total FROM invite_counts WHERE guild_id=? ORDER BY total DESC LIMIT 10", (ctx.guild.id,), "all")
    e = make_embed("🏆 Invite Leaderboard")
    for i, r in enumerate(rows, 1): e.add_field(name=f"#{i} • <@{r['user_id']}>", value=f"{r['total']} invites", inline=False)
    await ctx.reply(embed=e)

@bot.command(name="invite-bonus")
@commands.has_guild_permissions(manage_guild=True)
async def invite_bonus(ctx, member: discord.Member, amount: int):
    db("INSERT OR IGNORE INTO invite_counts(guild_id,user_id) VALUES(?,?)", (ctx.guild.id, member.id))
    db("UPDATE invite_counts SET bonus=MAX(0,bonus+?) WHERE guild_id=? AND user_id=?", (amount, ctx.guild.id, member.id))
    await ctx.reply(f"✅ Updated bonus invites for {member.mention} by {amount}.")

@bot.command(name="invite-remove")
@commands.has_guild_permissions(manage_guild=True)
async def invite_remove(ctx, member: discord.Member, amount: int):
    db("INSERT OR IGNORE INTO invite_counts(guild_id,user_id) VALUES(?,?)", (ctx.guild.id, member.id))
    db("UPDATE invite_counts SET uses=MAX(0,uses-?) WHERE guild_id=? AND user_id=?", (max(0, amount), ctx.guild.id, member.id))
    await ctx.reply(f"✅ Removed up to {amount} tracked invites from {member.mention}.")

@bot.command(name="invite-check")
async def invite_check(ctx, member: discord.Member):
    await invites_cmd(ctx, member)

@bot.command(name="invite-rewards")
@commands.has_guild_permissions(manage_guild=True)
async def invite_rewards(ctx, uses: int, role: discord.Role):
    db("INSERT INTO invite_rewards(guild_id,uses,role_id) VALUES(?,?,?) ON CONFLICT(guild_id,uses) DO UPDATE SET role_id=excluded.role_id", (ctx.guild.id, uses, role.id))
    await ctx.reply(f"🎁 Reward configured: **{uses} invites** → {role.mention}.")

# ----------------------------- Music (Lavalink) -----------------------------

music_queues: dict[int, list] = {}
now_playing: dict[int, object] = {}

async def music_play_next(guild_id: int):
    guild = bot.get_guild(guild_id)
    if guild is None:
        return

    player = guild.voice_client
    queue = music_queues.setdefault(guild_id, [])

    if not player or not queue:
        now_playing.pop(guild_id, None)
        return

    track = queue.pop(0)
    now_playing[guild_id] = track
    await player.play(track)

@bot.listen("on_wavelink_track_end")
async def music_track_end(payload: wavelink.TrackEndEventPayload):
    if payload.player:
        await music_play_next(payload.player.guild.id)

@bot.command(name="play")
async def play(ctx, *, query: str):
    if not ctx.author.voice or not ctx.author.voice.channel:
        return await send_error(ctx, "Pehle voice channel join karo.")

    try:
        results = await wavelink.Playable.search(query, source=wavelink.TrackSource.YouTube)

        if isinstance(results, wavelink.Playlist):
            tracks = list(results.tracks)
        else:
            tracks = list(results)

        if not tracks:
            return await send_error(ctx, "Koi track nahi mila.")

        player = ctx.guild.voice_client

        if player is None:
            player = await ctx.author.voice.channel.connect(cls=wavelink.Player)
        elif player.channel != ctx.author.voice.channel:
            return await send_error(ctx, "Music control karne ke liye mere voice channel mein aao.")

        queue = music_queues.setdefault(ctx.guild.id, [])
        if player.playing or player.paused:
            queue.extend(tracks)
            await ctx.reply(f"➕ Queue mein add kiya: **{tracks[0].title}**")
        else:
            now_playing[ctx.guild.id] = tracks[0]
            await player.play(tracks[0])
            queue.extend(tracks[1:])
            await ctx.reply(f"🎵 Now playing: **{tracks[0].title}**")

    except Exception as ex:
        log.exception("Lavalink play error")
        await send_error(ctx, f"Music error: `{str(ex)[:200]}`")

@bot.command(name="pause")
async def pause(ctx):
    player = ctx.guild.voice_client
    if player and player.playing:
        await player.pause(True)
        await ctx.reply("⏸️ Playback paused.")
    else:
        await send_error(ctx, "Kuch play nahi ho raha.")

@bot.command(name="resume")
async def resume(ctx):
    player = ctx.guild.voice_client
    if player and player.paused:
        await player.pause(False)
        await ctx.reply("▶️ Playback resumed.")
    else:
        await send_error(ctx, "Playback paused nahi hai.")

@bot.command(name="skip")
async def skip(ctx):
    player = ctx.guild.voice_client
    if player and (player.playing or player.paused):
        await player.stop()
        await ctx.reply("⏭️ Track skipped.")
    else:
        await send_error(ctx, "Kuch play nahi ho raha.")

@bot.command(name="stop")
async def stop(ctx):
    player = ctx.guild.voice_client
    music_queues[ctx.guild.id] = []
    now_playing.pop(ctx.guild.id, None)
    if player:
        await player.disconnect()
    await ctx.reply("⏹️ Music stopped aur queue clear.")

@bot.command(name="queue")
async def queue_cmd(ctx):
    queue = music_queues.get(ctx.guild.id, [])
    current = now_playing.get(ctx.guild.id)
    title = current.title if current else "Nothing"
    description = f"**Now playing:** {title}"

    if queue:
        description += "\n\n" + "\n".join(
            f"`{i}` {track.title}" for i, track in enumerate(queue[:10], 1)
        )
    else:
        description += "\n\nQueue is empty."

    await ctx.reply(embed=make_embed("🎵 Music Queue", description))

@bot.command(name="nowplaying")
async def nowplaying(ctx):
    track = now_playing.get(ctx.guild.id)
    if not track:
        return await send_error(ctx, "Nothing is playing.")
    await ctx.reply(embed=make_embed("🎶 Now Playing", f"**{track.title}**"))

# ----------------------------- Payments -----------------------------
@bot.command(name="pay-setup")
@commands.has_guild_permissions(manage_guild=True)
async def pay_setup(ctx, channel: discord.TextChannel):
    set_setting(ctx.guild.id, "payment_review_channel", str(channel.id))
    await ctx.reply(f"✅ Owner payment review channel set to {channel.mention}.")

@bot.command(name="pay")
async def pay(ctx, member: discord.User, amount: float, *, method: str):
    if ctx.author.id != OWNER_ID and not ctx.author.guild_permissions.manage_guild:
        return await send_error(ctx, "Only authorized server staff can create payment requests.")
    if amount <= 0 or amount > 10000000: return await send_error(ctx, "Enter a valid payment amount.")
    pid = db("INSERT INTO payments(guild_id,user_id,amount,method,created_at) VALUES(?,?,?,?,?)", (ctx.guild.id, member.id, amount, method[:60], now_ts()))
    e = make_embed("💳 INFINITEHOST PAYMENT REQUEST", f"Hello {member.mention}!\n\nYour payment request is ready.\n\n**🧾 Payment ID:** #{pid}\n**💰 Amount:** ₹{amount:.2f}\n**🏦 Method:** {method}\n**📌 Status:** Awaiting payment screenshot\n\nClick **Verify Payment** and upload your screenshot in this DM. The owner will review it manually.")
    try:
        qr_name = setting(ctx.guild.id, "payment_qr_file", "payment_qr.png")
        qr_file = ASSET_DIR / qr_name
        if qr_file.exists():
            await member.send(embed=e, file=discord.File(qr_file, filename="infinitehost-payment-qr" + qr_file.suffix), view=PaymentRequestView(pid))
        else:
            await member.send(embed=e, view=PaymentRequestView(pid))
        await ctx.reply(f"✅ Payment request **#{pid}** sent to {member.mention} by DM.")
    except discord.Forbidden:
        db("UPDATE payments SET status='dm_failed' WHERE id=?", (pid,))
        await send_error(ctx, "I could not DM that user. They may have DMs disabled.")

@bot.command(name="payment-qr")
@commands.has_guild_permissions(manage_guild=True)
async def payment_qr(ctx):
    if not ctx.message.attachments: return await send_error(ctx, "Attach your payment QR image to this command. Example: `!payment-qr` + image.")
    att = ctx.message.attachments[0]
    if not (att.content_type or "").startswith("image/"): return await send_error(ctx, "Please attach a PNG, JPG or WEBP image.")
    if att.size > 8 * 1024 * 1024: return await send_error(ctx, "QR image must be under 8 MB.")
    data = await att.read()
    ext = Path(att.filename).suffix.lower() or ".png"
    path = ASSET_DIR / f"payment_qr_{ctx.guild.id}{ext}"
    old_name = setting(ctx.guild.id, "payment_qr_file")
    if old_name:
        old_path = ASSET_DIR / old_name
        if old_path.exists() and old_path != path:
            old_path.unlink(missing_ok=True)
    path.write_bytes(data)
    # Keep a stable QR_PATH target by updating the saved extension in settings.
    set_setting(ctx.guild.id, "payment_qr_file", path.name)
    await ctx.reply("✅ Payment QR saved locally. It will remain available after bot restart as long as the data folder is kept.")

@bot.command(name="qr")
async def qr_cmd(ctx):
    filename = setting(ctx.guild.id, "payment_qr_file", "payment_qr.png")
    path = ASSET_DIR / filename
    if not path.exists(): return await send_error(ctx, "No QR saved yet. Admin: attach an image to `!payment-qr`.")
    await ctx.reply("💳 **INFINITEHOST PAYMENT QR**", file=discord.File(path, filename="infinitehost-payment-qr" + path.suffix))

@bot.command(name="payment-approve")
@is_owner()
async def payment_approve(ctx, payment_id: int):
    row = db("SELECT * FROM payments WHERE id=?", (payment_id,), "one")
    if not row: return await send_error(ctx, "Payment ID not found.")
    await finalize_payment_command(ctx, row, True)

@bot.command(name="payment-reject")
@is_owner()
async def payment_reject(ctx, payment_id: int):
    row = db("SELECT * FROM payments WHERE id=?", (payment_id,), "one")
    if not row: return await send_error(ctx, "Payment ID not found.")
    await finalize_payment_command(ctx, row, False)

async def finalize_payment_command(ctx, row, approved: bool):
    if row["status"] in ("approved", "rejected"): return await send_error(ctx, "This payment was already reviewed.")
    status = "approved" if approved else "rejected"
    db("UPDATE payments SET status=?,reviewed_by=? WHERE id=?", (status, ctx.author.id, row["id"]))
    try:
        user = bot.get_user(row["user_id"]) or await bot.fetch_user(row["user_id"])
        await user.send(embed=make_embed("✅ Payment Approved" if approved else "❌ Payment Rejected", f"Your payment request **#{row['id']}** for **₹{row['amount']:.2f}** has been **{status}** by the InfiniteHost owner."))
    except discord.HTTPException: pass
    await ctx.reply(f"Payment #{row['id']} marked **{status}**. User notified where DMs are available.")
    await send_named_log(ctx.guild, "payment_log_channel", make_embed("💳 Payment Decision", f"Payment **#{row['id']}** for <@{row['user_id']}> was **{status}** by {ctx.author.mention}. Amount: ₹{row['amount']:.2f}"))

@bot.command(name="payment-log-setup")
@commands.has_guild_permissions(manage_guild=True)
async def payment_log_setup(ctx, channel: discord.TextChannel):
    set_setting(ctx.guild.id, "payment_log_channel", str(channel.id))
    await ctx.reply(f"✅ Payment log channel set to {channel.mention}.")

# ----------------------------- Moderation -----------------------------
@bot.command(name="ban")
@commands.has_permissions(ban_members=True)
async def ban(ctx, member: discord.Member, *, reason: str = "No reason provided"):
    if member.top_role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id: return await send_error(ctx, "You cannot ban a member with an equal or higher role.")
    await member.ban(reason=f"{ctx.author}: {reason}")
    await ctx.reply(f"🔨 {member} has been banned. Reason: {reason}")

@bot.command(name="unban")
@commands.has_permissions(ban_members=True)
async def unban(ctx, user_id: int):
    user = await bot.fetch_user(user_id)
    await ctx.guild.unban(user, reason=f"Unbanned by {ctx.author}")
    await ctx.reply(f"✅ {user} has been unbanned.")

@bot.command(name="kick")
@commands.has_permissions(kick_members=True)
async def kick(ctx, member: discord.Member, *, reason: str = "No reason provided"):
    if member.top_role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id: return await send_error(ctx, "You cannot kick a member with an equal or higher role.")
    await member.kick(reason=f"{ctx.author}: {reason}")
    await ctx.reply(f"👢 {member} has been kicked. Reason: {reason}")

@bot.command(name="timeout")
@commands.has_permissions(moderate_members=True)
async def timeout(ctx, member: discord.Member, minutes: int, *, reason: str = "No reason provided"):
    if not 1 <= minutes <= 40320: return await send_error(ctx, "Timeout must be between 1 minute and 28 days.")
    if member.top_role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id: return await send_error(ctx, "You cannot timeout a member with an equal or higher role.")
    await member.timeout(timedelta(minutes=minutes), reason=f"{ctx.author}: {reason}")
    await ctx.reply(f"⏳ {member.mention} timed out for {minutes} minutes. Reason: {reason}")

@bot.command(name="untimeout")
@commands.has_permissions(moderate_members=True)
async def untimeout(ctx, member: discord.Member):
    await member.timeout(None, reason=f"Timeout removed by {ctx.author}")
    await ctx.reply(f"✅ Timeout removed for {member.mention}.")

@bot.command(name="warn")
@commands.has_permissions(moderate_members=True)
async def warn(ctx, member: discord.Member, *, reason: str):
    wid = db("INSERT INTO warnings(guild_id,user_id,moderator_id,reason,created_at) VALUES(?,?,?,?,?)", (ctx.guild.id, member.id, ctx.author.id, reason[:500], now_ts()))
    try: await member.send(embed=make_embed("⚠️ Server Warning", f"You received a warning in **{ctx.guild.name}**.\nReason: {reason}"))
    except discord.HTTPException: pass
    await ctx.reply(f"⚠️ Warned {member.mention}. Warning ID: #{wid}.")

@bot.command(name="purge")
@commands.has_permissions(manage_messages=True)
async def purge(ctx, amount: int = 100):
    if not 1 <= amount <= 5000: return await send_error(ctx, "Choose a limit between 1 and 5000.")
    deleted = await ctx.channel.purge(limit=amount + 1, bulk=True, reason=f"Purge by {ctx.author}")
    msg = await ctx.send(f"🧹 Deleted **{max(0, len(deleted)-1)}** messages.")
    await asyncio.sleep(5)
    try: await msg.delete()
    except discord.HTTPException: pass

# ----------------------------- Protection -----------------------------
@bot.command(name="antispam")
@commands.has_guild_permissions(manage_guild=True)
async def antispam(ctx, state: str):
    set_setting(ctx.guild.id, "antispam", "1" if parse_on_off(state) else "0")
    await ctx.reply(f"🛡️ Anti-spam {'enabled' if parse_on_off(state) else 'disabled'}.")

@bot.command(name="antilink")
@commands.has_guild_permissions(manage_guild=True)
async def antilink(ctx, state: str):
    set_setting(ctx.guild.id, "antilink", "1" if parse_on_off(state) else "0")
    await ctx.reply(f"🔗 Anti-link {'enabled' if parse_on_off(state) else 'disabled'}.")

@bot.command(name="antiraid")
@commands.has_guild_permissions(manage_guild=True)
async def antiraid(ctx, state: str):
    set_setting(ctx.guild.id, "antiraid", "1" if parse_on_off(state) else "0")
    await ctx.reply(f"🚨 Anti-raid {'enabled' if parse_on_off(state) else 'disabled'}.")

@bot.command(name="antibot")
@commands.has_guild_permissions(manage_guild=True)
async def antibot(ctx, state: str):
    set_setting(ctx.guild.id, "antibot", "1" if parse_on_off(state) else "0")
    await ctx.reply(f"🤖 Anti-bot {'enabled' if parse_on_off(state) else 'disabled'}.")

@bot.command(name="lockdown")
@commands.has_guild_permissions(manage_guild=True)
async def lockdown(ctx):
    done = 0
    for ch in ctx.guild.text_channels:
        try:
            await ch.set_permissions(ctx.guild.default_role, send_messages=False, reason=f"Lockdown by {ctx.author}")
            done += 1
        except discord.Forbidden: pass
    await ctx.reply(f"🔒 Lockdown applied to {done} text channels. `!unlockdown` restores the default send permission.")

@bot.command(name="unlockdown")
@commands.has_guild_permissions(manage_guild=True)
async def unlockdown(ctx):
    done = 0
    for ch in ctx.guild.text_channels:
        try:
            overwrite = ch.overwrites_for(ctx.guild.default_role)
            overwrite.send_messages = None
            await ch.set_permissions(ctx.guild.default_role, overwrite=overwrite, reason=f"Unlockdown by {ctx.author}")
            done += 1
        except discord.Forbidden: pass
    await ctx.reply(f"🔓 Lockdown cleared in {done} text channels.")

@bot.command(name="protection-logs")
@commands.has_guild_permissions(manage_guild=True)
async def protection_logs(ctx, channel: discord.TextChannel):
    set_setting(ctx.guild.id, "protection_log_channel", str(channel.id))
    await ctx.reply(f"✅ Protection logs will be sent to {channel.mention}.")

# ----------------------------- Giveaways -----------------------------
active_giveaway_tasks: dict[int, asyncio.Task] = {}

async def _giveaway_timer(giveaway_id: int, end_at: int):
    try:
        await asyncio.sleep(max(0, end_at - now_ts()))
        row = db("SELECT * FROM giveaways WHERE id=?", (giveaway_id,), "one")
        if not row or row["status"] != "active" or row["end_at"] > now_ts():
            return
        entries = db("SELECT user_id FROM giveaway_entries WHERE giveaway_id=?", (giveaway_id,), "all")
        winner = random.choice(entries)["user_id"] if entries else None
        db("UPDATE giveaways SET status='ended' WHERE id=?", (giveaway_id,))
        guild = bot.get_guild(row["guild_id"])
        channel = guild.get_channel(row["channel_id"]) if guild else None
        if channel:
            try:
                msg = await channel.fetch_message(row["message_id"])
                e = make_embed("🎉 GIVEAWAY ENDED", f"**Prize:** {row['prize']}\n**Winner:** {f'<@{winner}>' if winner else 'No entries'}\n**Giveaway ID:** #{giveaway_id}")
                await msg.edit(embed=e, view=None)
                await channel.send(f"🎊 Congratulations <@{winner}>! You won **{row['prize']}**." if winner else f"Giveaway **#{giveaway_id}** ended with no entries.")
            except discord.HTTPException:
                pass
    except asyncio.CancelledError:
        pass
    finally:
        if active_giveaway_tasks.get(giveaway_id) is asyncio.current_task():
            active_giveaway_tasks.pop(giveaway_id, None)

def schedule_giveaway(giveaway_id: int, end_at: int):
    old_task = active_giveaway_tasks.get(giveaway_id)
    if old_task and not old_task.done():
        old_task.cancel()
    active_giveaway_tasks[giveaway_id] = asyncio.create_task(_giveaway_timer(giveaway_id, end_at))

@bot.command(name="gstart")
@commands.has_guild_permissions(manage_guild=True)
async def gstart(ctx, minutes: int, *, prize: str):
    if not 1 <= minutes <= 10080: return await send_error(ctx, "Giveaway duration must be 1–10080 minutes.")
    end_at = now_ts() + minutes * 60
    gid = db("INSERT INTO giveaways(guild_id,channel_id,host_id,prize,end_at) VALUES(?,?,?,?,?)", (ctx.guild.id, ctx.channel.id, ctx.author.id, prize[:200], end_at))
    e = make_embed("🎉 INFINITEHOST GIVEAWAY", f"**Prize:** {prize}\n**Hosted by:** {ctx.author.mention}\n**Ends:** <t:{end_at}:R>\n**Giveaway ID:** #{gid}\n\nClick below to enter!")
    msg = await ctx.send(embed=e, view=GiveawayJoinView())
    db("UPDATE giveaways SET message_id=? WHERE id=?", (msg.id, gid))
    schedule_giveaway(gid, end_at)

async def finish_giveaway(ctx_or_interaction, gid: int, reroll: bool = False):
    row = db("SELECT * FROM giveaways WHERE id=?", (gid,), "one")
    if not row: return None, "Giveaway not found."
    entries = db("SELECT user_id FROM giveaway_entries WHERE giveaway_id=?", (gid,), "all")
    if not entries: winner = None
    else: winner = random.choice(entries)["user_id"]
    if not reroll: db("UPDATE giveaways SET status='ended' WHERE id=?", (gid,))
    return winner, row

@bot.command(name="gend")
@commands.has_guild_permissions(manage_guild=True)
async def gend(ctx, giveaway_id: int):
    winner, row = await finish_giveaway(ctx, giveaway_id)
    if isinstance(row, str): return await send_error(ctx, row)
    if row["guild_id"] != ctx.guild.id: return await send_error(ctx, "That giveaway belongs to another server.")
    db("UPDATE giveaways SET status='ended' WHERE id=?", (giveaway_id,))
    await ctx.reply(f"🎉 Giveaway **#{giveaway_id}** ended! Winner: {f'<@{winner}>' if winner else 'No entries'}")

@bot.command(name="greroll")
@commands.has_guild_permissions(manage_guild=True)
async def greroll(ctx, giveaway_id: int):
    winner, row = await finish_giveaway(ctx, giveaway_id, True)
    if isinstance(row, str): return await send_error(ctx, row)
    if row["guild_id"] != ctx.guild.id: return await send_error(ctx, "That giveaway belongs to another server.")
    await ctx.reply(f"🎲 New winner for giveaway #{giveaway_id}: {f'<@{winner}>' if winner else 'No entries'}")

@bot.command(name="glist")
async def glist(ctx):
    rows = db("SELECT id,prize,end_at FROM giveaways WHERE guild_id=? AND status='active' ORDER BY end_at", (ctx.guild.id,), "all")
    e = make_embed("🎁 Active Giveaways")
    for r in rows: e.add_field(name=f"#{r['id']} • {r['prize']}", value=f"Ends <t:{r['end_at']}:R>", inline=False)
    if not rows: e.description = "No active giveaways."
    await ctx.reply(embed=e)

@bot.command(name="gpause")
@commands.has_guild_permissions(manage_guild=True)
async def gpause(ctx, giveaway_id: int):
    row = db("SELECT * FROM giveaways WHERE id=? AND guild_id=? AND status='active'", (giveaway_id, ctx.guild.id), "one")
    if not row: return await send_error(ctx, "Active giveaway not found.")
    remaining = max(0, row["end_at"] - now_ts())
    db("UPDATE giveaways SET status='paused',paused_remaining=? WHERE id=?", (remaining, giveaway_id))
    task = active_giveaway_tasks.get(giveaway_id)
    if task and not task.done(): task.cancel()
    await ctx.reply(f"⏸️ Giveaway #{giveaway_id} paused.")

@bot.command(name="gresume")
@commands.has_guild_permissions(manage_guild=True)
async def gresume(ctx, giveaway_id: int):
    row = db("SELECT * FROM giveaways WHERE id=? AND guild_id=? AND status='paused'", (giveaway_id, ctx.guild.id), "one")
    if not row: return await send_error(ctx, "Paused giveaway not found.")
    new_end = now_ts() + row["paused_remaining"]
    db("UPDATE giveaways SET status='active',end_at=? WHERE id=?", (new_end, giveaway_id))
    schedule_giveaway(giveaway_id, new_end)
    await ctx.reply(f"▶️ Giveaway #{giveaway_id} resumed.")

@bot.command(name="gdelete")
@commands.has_guild_permissions(manage_guild=True)
async def gdelete(ctx, giveaway_id: int):
    db("DELETE FROM giveaway_entries WHERE giveaway_id=?", (giveaway_id,))
    db("DELETE FROM giveaways WHERE id=? AND guild_id=?", (giveaway_id, ctx.guild.id))
    await ctx.reply(f"🗑️ Giveaway #{giveaway_id} deleted from the database.")

# ----------------------------- Admin tools -----------------------------
@bot.command(name="serverinfo")
async def serverinfo(ctx):
    g = ctx.guild
    e = make_embed(f"🏰 {g.name}", f"**Owner:** {g.owner.mention if g.owner else 'Unknown'}\n**Members:** {g.member_count}\n**Created:** <t:{int(g.created_at.timestamp())}:D>\n**Channels:** {len(g.channels)}\n**Roles:** {len(g.roles)}\n**Boosts:** {g.premium_subscription_count}")
    if g.icon: e.set_thumbnail(url=g.icon.url)
    await ctx.reply(embed=e)

@bot.command(name="userinfo")
async def userinfo(ctx, member: Optional[discord.Member] = None):
    member = member or ctx.author
    e = make_embed(f"👤 {member}", f"**ID:** `{member.id}`\n**Joined:** <t:{int(member.joined_at.timestamp())}:R>\n**Created:** <t:{int(member.created_at.timestamp())}:R>\n**Top role:** {member.top_role.mention}\n**Bot:** {'Yes' if member.bot else 'No'}")
    e.set_thumbnail(url=member.display_avatar.url)
    await ctx.reply(embed=e)

@bot.command(name="roleinfo")
async def roleinfo(ctx, role: discord.Role):
    e = make_embed(f"🎭 {role.name}", f"**ID:** `{role.id}`\n**Members:** {len(role.members)}\n**Color:** `{role.color}`\n**Mentionable:** {role.mentionable}\n**Hoisted:** {role.hoist}\n**Position:** {role.position}")
    await ctx.reply(embed=e)

@bot.command(name="channelinfo")
async def channelinfo(ctx, channel: discord.TextChannel):
    e = make_embed(f"📝 #{channel.name}", f"**ID:** `{channel.id}`\n**Category:** {channel.category}\n**Created:** <t:{int(channel.created_at.timestamp())}:R>\n**Topic:** {channel.topic or 'None'}")
    await ctx.reply(embed=e)

@bot.command(name="say")
@commands.has_guild_permissions(manage_messages=True)
async def say(ctx, *, text: str):
    await ctx.message.delete()
    await ctx.send(text[:2000], allowed_mentions=discord.AllowedMentions.none())

@bot.command(name="embed")
@commands.has_guild_permissions(manage_messages=True)
async def embed_cmd(ctx, *, content: str):
    parts = content.split("|", 1)
    if len(parts) != 2: return await send_error(ctx, "Use: `!embed Title | Description`")
    await ctx.send(embed=make_embed(parts[0][:256], parts[1][:4000]))

@bot.command(name="botstats")
async def botstats(ctx):
    e = make_embed("🤖 InfiniteHost-Bot Statistics", f"**Servers:** {len(bot.guilds)}\n**Users:** {sum(g.member_count or 0 for g in bot.guilds)}\n**Latency:** {round(bot.latency*1000)} ms\n**Commands:** {len(bot.commands)}\n**Python:** {os.sys.version.split()[0]}\n**discord.py:** {discord.__version__}")
    await ctx.reply(embed=e)

# ----------------------------- Events -----------------------------
_lavalink_connected = False

@bot.event
async def on_ready():
    global _lavalink_connected
    if not _lavalink_connected:
        password = os.getenv("LAVALINK_PASSWORD")
        if not password:
            log.error("LAVALINK_PASSWORD .env mein missing hai.")
        else:
            try:
                node = wavelink.Node(
                    uri="http://lavalink:2333",
                    password=password,
                    identifier="INFINITEHOST"
                )
                await wavelink.Pool.connect(client=bot, nodes=[node])
                _lavalink_connected = True
                log.info("Lavalink connected successfully.")
            except Exception:
                log.exception("Lavalink connection failed.")

    log.info("Logged in as %s (%s)", bot.user, bot.user.id)
    await bot.change_presence(activity=discord.Activity(type=discord.ActivityType.watching, name=BOT_STATUS))
    for guild in bot.guilds:
        try:
            invites = await guild.invites()
            invite_cache[guild.id] = {i.code: i.uses or 0 for i in invites}
        except discord.Forbidden:
            pass
    # Re-register persistent views after reconnect/restart.
    bot.add_view(TicketPanelView())
    bot.add_view(TicketControlsView())
    bot.add_view(VerifyView())
    bot.add_view(GiveawayJoinView())
    for pending in db("SELECT id,review_message_id FROM payments WHERE status='submitted' AND review_message_id>0", fetch="all"):
        try: bot.add_view(PaymentReviewView(pending["id"]), message_id=pending["review_message_id"])
        except Exception: pass
    for giveaway in db("SELECT id,end_at FROM giveaways WHERE status='active'", fetch="all"):
        schedule_giveaway(giveaway["id"], giveaway["end_at"])
    log.info("InfiniteHost-Bot is ready. Prefix: %s", PREFIX)

@bot.event
async def on_member_join(member: discord.Member):
    await post_member_message(member, "welcome")
    # Basic burst-join protection: kick new arrivals during a short raid burst (disabled by default).
    if setting(member.guild.id, "antiraid") == "1":
        recent = [t for t in raid_cache.get(member.guild.id, []) if time.time() - t < 10]
        recent.append(time.time())
        raid_cache[member.guild.id] = recent
        if len(recent) >= 8:
            try:
                await member.kick(reason="Anti-raid protection: join burst detected")
                await send_log(member.guild, make_embed("🚨 Anti-raid Triggered", f"Removed {member} during a burst of {len(recent)} joins in 10 seconds."))
            except discord.Forbidden:
                pass
            return
    # Invite tracking (requires Manage Server permission)
    if setting(member.guild.id, "invite_tracking") == "1":
        try:
            current = await member.guild.invites()
            before = invite_cache.get(member.guild.id, {})
            used = next((i for i in current if (i.uses or 0) > before.get(i.code, 0)), None)
            invite_cache[member.guild.id] = {i.code: i.uses or 0 for i in current}
            if used and used.inviter:
                db("INSERT OR IGNORE INTO invite_counts(guild_id,user_id) VALUES(?,?)", (member.guild.id, used.inviter.id))
                db("UPDATE invite_counts SET uses=uses+1 WHERE guild_id=? AND user_id=?", (member.guild.id, used.inviter.id))
                rewards = db("SELECT role_id FROM invite_rewards WHERE guild_id=? AND uses <= (SELECT uses+bonus FROM invite_counts WHERE guild_id=? AND user_id=?) ORDER BY uses DESC LIMIT 1", (member.guild.id, member.guild.id, used.inviter.id), "one")
                if rewards:
                    role = member.guild.get_role(rewards["role_id"])
                    inviter = member.guild.get_member(used.inviter.id)
                    if role and inviter:
                        try: await inviter.add_roles(role, reason="Invite reward")
                        except discord.Forbidden: pass
        except discord.Forbidden:
            pass
    # Optional anti-bot join protection
    if member.bot and setting(member.guild.id, "antibot") == "1":
        try:
            await member.kick(reason="Anti-bot protection enabled")
            await send_named_log(member.guild, "protection_log_channel", make_embed("🤖 Anti-bot Protection", f"Removed bot account {member} ({member.id}) after join."))
        except discord.Forbidden:
            pass

@bot.event
async def on_member_remove(member: discord.Member):
    await post_member_message(member, "goodbye")

spam_cache: dict[tuple[int, int], list[float]] = {}
raid_cache: dict[int, list[float]] = {}

owner_ping_cache: dict[tuple[int, int], list[float]] = {}
ai_chat_cooldowns: dict[tuple[int, int], float] = {}

@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return
    # Payment screenshot intake in DMs.
    if isinstance(message.channel, discord.DMChannel) and message.attachments:
        row = db("SELECT * FROM payments WHERE user_id=? AND status='awaiting_screenshot' ORDER BY id DESC LIMIT 1", (message.author.id,), "one")
        if row:
            att = message.attachments[0]
            if not (att.content_type or "").startswith("image/"):
                await message.channel.send("Please upload a screenshot as an image file.")
            else:
                db("UPDATE payments SET screenshot_url=?,status='submitted' WHERE id=?", (att.url, row["id"]))
                guild = bot.get_guild(row["guild_id"])
                review_channel = await get_text_channel(guild, "payment_review_channel") if guild else None
                if review_channel:
                    e = make_embed(f"🔔 PAYMENT REVIEW • #{row['id']}", f"**Customer:** <@{row['user_id']}> (`{row['user_id']}`)\n**Amount:** ₹{row['amount']:.2f}\n**Method:** {row['method']}\n**Submitted:** <t:{now_ts()}:R>\n\nPlease inspect the screenshot and verify the transaction in your payment provider before approving.")
                    e.set_image(url=att.url)
                    review_msg = await review_channel.send(embed=e, view=PaymentReviewView(row["id"]))
                    db("UPDATE payments SET review_message_id=? WHERE id=?", (review_msg.id, row["id"]))
                await message.channel.send("✅ Screenshot received and forwarded to the owner for manual review. This bot cannot verify bank settlement automatically.")
        return
    if message.guild:
        g = message.guild
        # Anti-spam: 6 messages in 7 seconds.
        if setting(g.id, "antispam") == "1" and not staff_or_admin(message.author):
            key = (g.id, message.author.id)
            timestamps = [t for t in spam_cache.get(key, []) if time.time() - t < 7]
            timestamps.append(time.time())
            spam_cache[key] = timestamps
            if len(timestamps) >= 6:
                try:
                    await message.channel.purge(limit=6, check=lambda m: m.author.id == message.author.id)
                    await message.channel.send(f"⚠️ {message.author.mention}, slow down. Anti-spam was triggered.", delete_after=6)
                    await send_named_log(g, "protection_log_channel", make_embed("🛡️ Anti-spam Triggered", f"Member: {message.author.mention}\nChannel: {message.channel.mention}"))
                except discord.Forbidden: pass
                spam_cache[key] = []
                return
        if setting(g.id, "antilink") == "1" and not staff_or_admin(message.author):
            if re.search(r"https?://|discord\.gg/|www\.", message.content, re.I):
                try: await message.delete()
                except discord.Forbidden: pass
                await message.channel.send(f"🔗 {message.author.mention}, links are not allowed here.", delete_after=6)
                await send_named_log(g, "protection_log_channel", make_embed("🔗 Anti-link Triggered", f"Member: {message.author.mention}\nChannel: {message.channel.mention}"))
                return
        # Leveling XP (ignore commands and short messages).
        if not message.content.startswith(PREFIX) and len(message.content.strip()) >= 4:
            row = ensure_level(g.id, message.author.id)
            xp_gain = int(setting(g.id, "xp_per_message", "15"))
            new_xp = row["xp"] + random.randint(max(1, xp_gain // 2), xp_gain)
            new_level = row["level"]
            while new_xp >= (new_level + 1) * 100:
                new_level += 1
            db("UPDATE levels SET xp=?,level=? WHERE guild_id=? AND user_id=?", (new_xp, new_level, g.id, message.author.id))
            if new_level > row["level"]:
                channel = await get_text_channel(g, "level_channel") or message.channel
                template = setting(g.id, "level_message", "🎉 {user} reached level **{level}**!")
                await channel.send(template.replace("{user}", message.author.mention).replace("{level}", str(new_level)))
                role_id = setting(g.id, f"level_role_{new_level}")
                role = g.get_role(int(role_id)) if role_id and role_id.isdigit() else None
                if role:
                    try: await message.author.add_roles(role, reason="Level reward")
                    except discord.Forbidden: pass
    
    # Malik-only natural-language moderation and owner ping protection.
    if message.guild and OWNER_ID:
        if message.author.id == OWNER_ID:
            targets = [m for m in message.mentions if not m.bot and m.id != OWNER_ID]
            roles = list(message.role_mentions)
            content = message.content.lower()

            if targets:
                target = targets[0]
                action = None
                if re.search(r"\b(ban|banned|ban kar|ban kar dunga|ban kar duga)\b", content):
                    action = "ban"
                elif re.search(r"\b(kick|kicked|kick kar|kick kar dunga|kick kar duga)\b", content):
                    action = "kick"
                elif re.search(r"\b(timeout|time out|timeout de|timeout dedu|timeout kar)\b", content):
                    action = "timeout"
                elif roles and re.search(r"\b(role hata|role remove|role le|role nikal)\b", content):
                    action = "role"

                if action:
                    if target.top_role >= message.guild.me.top_role:
                        await message.reply("Malik, is member ka role mere role ke barabar ya upar hai. Main action nahi kar sakta.")
                    else:
                        try:
                            if action == "ban":
                                await target.ban(reason=f"Owner instruction by {message.author}")
                                await message.reply(f"Done Malik. {target} ko ban kar diya.")
                            elif action == "kick":
                                await target.kick(reason=f"Owner instruction by {message.author}")
                                await message.reply(f"Done Malik. {target} ko kick kar diya.")
                            elif action == "timeout":
                                await target.timeout(timedelta(minutes=10), reason=f"Owner instruction by {message.author}")
                                await message.reply(f"Done Malik. {target.mention} ko 10 minute timeout kar diya.")
                            elif action == "role":
                                removable = [r for r in roles if r in target.roles and r < message.guild.me.top_role and not r.is_default()]
                                if not removable:
                                    await message.reply("Malik, mentioned role is member ke paas nahi hai ya main usse remove nahi kar sakta.")
                                else:
                                    await target.remove_roles(*removable, reason=f"Owner instruction by {message.author}")
                                    await message.reply(f"Done Malik. {', '.join(r.name for r in removable)} role remove kar diya.")
                        except discord.Forbidden:
                            await message.reply("Sorry Malik, mere paas required permission nahi hai.")
                        except discord.HTTPException:
                            log.exception("Owner natural moderation action failed")
                            await message.reply("Malik, Discord action complete nahi kar paya. Please try again.")
                    return

        # Warn users who repeatedly ping Malik.
        if any(m.id == OWNER_ID for m in message.mentions) and message.author.id != OWNER_ID:
            now = time.time()
            key = (message.guild.id, message.author.id)
            recent = [t for t in owner_ping_cache.get(key, []) if now - t < 60]
            recent.append(now)
            owner_ping_cache[key] = recent
            if len(recent) == 2:
                await message.reply(f"{message.author.mention} Malik ko baar-baar ping kyun kar raha hai? Mujhse baat kar, aur ab spam mat kar.")
                owner_ping_cache[key] = []

    # AI responds only when directly mentioned or when replying to a bot message.
    if message.guild and not message.content.startswith(PREFIX):
        mentioned = bot.user in message.mentions if bot.user else False
        replied_to_bot = False
        if message.reference and message.reference.message_id:
            try:
                ref = message.reference.resolved or await message.channel.fetch_message(message.reference.message_id)
                replied_to_bot = bool(bot.user and ref.author.id == bot.user.id)
            except (discord.HTTPException, AttributeError): pass
        configured_channel = setting(message.guild.id, "ai_chat_channel", "") if message.guild else ""
        passive_chat = bool(configured_channel and configured_channel.isdigit()
                            and message.channel.id == int(configured_channel))
        cooldown_key = (message.guild.id, message.author.id) if message.guild else (0, 0)
        cooldown_ok = time.time() - ai_chat_cooldowns.get(cooldown_key, 0) >= 12
        if (mentioned or replied_to_bot or (passive_chat and cooldown_ok)) and not message.content.startswith(PREFIX):
            if passive_chat and not mentioned and not replied_to_bot:
                ai_chat_cooldowns[cooldown_key] = time.time()
            prompt=re.sub(rf"<@!?{bot.user.id}>","",message.content).strip() if bot.user else message.content.strip()
            if not prompt and message.attachments: prompt="Please describe the attached content."
            if prompt:
                try:
                    async with message.channel.typing():
                        response=await ai_answer(message.guild.id,message.channel.id,message.author.id,message.author.display_name,prompt,ai_is_respected(message.guild.id,message.author.id))
                    await message.reply(response[:1900],mention_author=False)
                except Exception as ex:
                    log.exception("AI response failed")
                    await message.reply(f"AI ERROR: {str(ex)[:1500]}",mention_author=False)
    await bot.process_commands(message)

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.MissingPermissions):
        return await send_error(ctx, "You do not have permission to use this command.")
    if isinstance(error, commands.BotMissingPermissions):
        return await send_error(ctx, "I am missing permissions required for this action.")
    if isinstance(error, commands.MissingRequiredArgument):
        return await send_error(ctx, f"Missing argument: `{error.param.name}`. Use `!help` for command usage.")
    if isinstance(error, commands.BadArgument):
        return await send_error(ctx, "Invalid argument. Check mentions, channel, role or number and try again.")
    if isinstance(error, commands.CommandOnCooldown):
        return await send_error(ctx, f"Please wait {error.retry_after:.1f} seconds before trying again.")
    if isinstance(error, commands.CheckFailure):
        return await send_error(ctx, "You are not authorized to use this command.")
    log.exception("Command error", exc_info=error)
    await send_error(ctx, "An unexpected error occurred. Check bot logs for details.")

# ----------------------------- Startup -----------------------------
async def main():
    if not TOKEN or TOKEN == "paste_your_bot_token_here":
        raise RuntimeError("BOT_TOKEN is missing. Add your Discord bot token to the .env file.")
    if OWNER_ID <= 0:
        log.warning("OWNER_ID is not set. Owner-only payment approval commands will not work until configured.")
    init_db()
    await bot.load_extension("ai_manager")
    async with bot:
        await bot.start(TOKEN)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Bot stopped.")
