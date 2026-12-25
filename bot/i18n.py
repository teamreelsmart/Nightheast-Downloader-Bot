"""Bilingual (English & Hinglish) user interface strings."""

from __future__ import annotations

SUPPORTED_LANGUAGES = ("hinglish", "en")


def normalize_lang(lang: str | None) -> str:
    if lang in SUPPORTED_LANGUAGES:
        return lang
    return "hinglish"


_STRINGS: dict[str, dict[str, str]] = {
    "hinglish": {
        "btn_premium": "💎 Premium (₹{price})",
        "btn_profile": "👤 My Profile",
        "btn_help": "❓ How to Use",
        "btn_support": "🆘 Support",
        "btn_back": "⬅️ Back",
        "btn_home": "🏠 Main Menu",
        "btn_buy_now": "💳 Buy Now (₹{price})",
        "btn_send_ss": "📤 Send Payment Screenshot",
        "btn_cancel": "❌ Cancel",
        "btn_download": "⬇️ Download File",
        "btn_fast_download": "⚡ Fast DL ({quality})",
        "btn_download_all": "⬇️ Download All ({count} files)",
        "btn_watch_miniapp": "▶️ Watch in Mini App",
        "btn_watch_low_miniapp": "▶️ Play {quality} in Mini App",
        "btn_watch_ad_low_miniapp": "▶️ Watch Ad & Play {quality}",
        "btn_watch_ad_play": "▶️ Watch Ad & Play",
        "btn_watch_ad_download": "🎬 Watch Ad & Download (+{bonus})",
        "btn_refresh_preview": "🔄 Refresh",
        "btn_miniapp": "📱 Mini App",
        "btn_earn_bonus": "🎁 Earn +1 Download",
        "btn_upgrade": "💎 Upgrade (₹{price})",
        "btn_verify_fj": "✅ Verify Membership",
        "btn_join_channel": "📢 Join {title}",
        "btn_switch_lang": "🌐 Language: English",
        "btn_back_folder": "📁 Back to Folder",
        "welcome_default": (
            "Koi bhi <b>Nightheast link</b> ya video UUID send karein — bot pehle video ki details "
            "aur thumbnail dikhayega, phir aap <b>Download</b> ya <b>Mini App Stream</b> choose kar sakte hain."
        ),
        "plan_premium_line": "💎 <b>ᴘʟᴀɴ:</b> Premium (Unlimited / day)",
        "plan_free_line": "🆓 <b>ᴘʟᴀɴ:</b> Free ({used}/{limit} used today)",
        "plan_ad_required_line": "🆓 <b>ᴘʟᴀɴ:</b> Ad-Supported (Har video se pehle Ad | Credits: {credits})",
        "max_size_line": "📦 <b>ᴍᴀx ꜰɪʟᴇ ꜱɪᴢᴇ:</b> {size}",
        "banned": "🚫 Aapka account ban hai. Admin se contact karein.",
        "maintenance": "🛠 <b>Bot Maintenance Mode</b>\n\nAbhi update chal raha hai, thodi der baad try karein.",
        "fj_title": "Channel Membership Required",
        "fj_body": "Bot use karne ke liye pehle neeche diye gaye channel(s) join karein, phir <b>✅ Verify Membership</b> par click karein.",
        "fj_not_joined": "Abhi sabhi required channels join nahi kiye hain.",
        "fj_verified": "✅ <b>Verified!</b>",
        "profile_title": "My Profile & Plan",
        "profile_lang_name": "🇮🇳 Hinglish",
        "profile_body": (
            "🆔 <b>User ID:</b> <code>{user_id}</code>\n"
            "📛 <b>Name:</b> {name}\n"
            "🔗 <b>Username:</b> {username}\n"
            "🌐 <b>Language:</b> {lang_label}\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "💠 <b>Plan:</b> {plan_str}\n"
            "📥 <b>Daily Quota:</b> {quota_str}\n"
            "📦 <b>Max File Size:</b> {max_size}\n"
            "📈 <b>Total Downloads:</b> {total_dl} ({total_data})"
        ),
        "lang_switched": "✅ Language <b>Hinglish</b> par set ho gayi!",
        "help_title": "How to Use",
        "help_body": (
            "1️⃣ Koi bhi <b>Nightheast link</b> ya video UUID bhejein (e.g. <code>https://nightheast.com/video/UUID ACCESS_CODE</code>).\n"
            "2️⃣ Agar admin ne default access code set kiya hai to sirf link bhej sakte hain.\n"
            "3️⃣ Bot aapko video ka <b>Thumbnail, Title, Size &amp; Duration</b> dikhayega.\n"
            "4️⃣ <b>Download File</b> dabakar MP4 file Telegram par paayein, ya <b>Mini App</b> me play karein.\n"
            "5️⃣ Daily free limit 0 hone par har video watch &amp; download karne se pehle ek short ad dekhna hoga."
        ),
        "premium_already": (
            "✅ Aapka <b>Premium Plan</b> already active hai!\n"
            "📅 <b>Valid Till:</b> {expiry}\n"
            "📦 <b>Max File Size:</b> {max_size}\n"
            "♾ <b>Daily Limit:</b> Unlimited"
        ),
        "premium_offer": (
            "✨ <b>Benefits:</b>\n"
            "• ♾ <b>Unlimited</b> daily Nightheast downloads &amp; ad-free streaming\n"
            "• 📦 Up to <b>{max_size}</b> per file\n"
            "• ⚡ Priority fast server processing\n"
            "• 🎬 Full HD streamable video + thumbnail\n\n"
            "💰 <b>Price:</b> ₹{price} for {days} days (1 Month)\n"
            "👇 Buy karne ke liye neeche <b>Buy Now</b> par click karein."
        ),
        "upi_not_set": "Admin ne abhi UPI ID set nahi ki hai.",
        "qr_caption": (
            "💳 <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "💰 <b>Amount:</b> ₹{price} ({days} Days)\n"
            "🏦 <b>UPI ID:</b> <code>{upi_id}</code>\n"
            "📝 <b>Note / Remark:</b> <code>{user_id}</code>\n\n"
            "1️⃣ Upar diya gaya QR kisi bhi UPI app (GPay / PhonePe / Paytm) se scan karein.\n"
            "2️⃣ Payment ke baad neeche <b>📤 Send Payment Screenshot</b> button dabayein."
        ),
        "send_ss_prompt": (
            "📸 <b>{title}</b>\n\n"
            "Ab apna payment screenshot <b>Photo</b> ke roop me send karein.\n"
            "<i>Cancel karne ke liye neeche Cancel dabayein ya /cancel bhejein.</i>"
        ),
        "send_ss_need_photo": "⚠️ Kripya payment ka <b>Photo screenshot</b> bhejein (ya /cancel karein).",
        "ss_received": (
            "✅ <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🆔 <b>Request ID:</b> <code>{req_id}</code>\n\n"
            "⏳ Aapka payment admin ko verification ke liye bhej diya gaya hai.\n"
            "<b>Aapka premium 10 se 15 minutes me activate ho jayega!</b> 💎"
        ),
        "fetching_link": "🔍 <b>{title}</b>",
        "fetching_title": "Fetching Nightheast Video...",
        "access_code_missing": (
            "🔑 <b>Access Code Required</b>\n\n"
            "Nightheast video fetch karne ke liye link ke saath creator access code bhi bhejein:\n"
            "<code>https://nightheast.com/video/VIDEO_ID ACCESS_CODE</code>\n"
            "ya\n"
            "<code>VIDEO_ID | ACCESS_CODE</code>"
        ),
        "no_active_key": "⚠️ Abhi koi API token active nahi hai. Admin /admin me jakar API token ON karein.",
        "no_files_found": "❌ Is link me koi downloadable file nahi mili.",
        "already_downloading": "⏳ Aapka ek download already chal raha hai. Complete hone ka wait karein.",
        "queued": "⏳ <b>{title}</b>\n📄 <code>{name}</code>\nDoosre downloads complete hone ka wait ho raha hai.",
        "preparing_video": "🎬 <b>{title}</b>\n📄 <code>{name}</code>",
        "stage_download": "Downloading to Server...",
        "stage_fast_download": "Fast Stream Downloading...",
        "stage_upload": "Uploading to Telegram...",
        "preview_card": (
            "🎬 <b>{name}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📦 <b>Size:</b> {size}\n"
            "🎞 <b>Quality:</b> {quality}\n"
            "📺 <b>Stream Qualities:</b> {stream_qualities}\n"
            "⏱ <b>Duration:</b> {duration}\n"
            "💠 <b>Your Status:</b> {quota_status}"
        ),
        "limit_reached_badge": "⚠️ Daily Free Limit Reached ({used}/{limit})",
        "ad_required_badge": "🎬 Ad Required (Watch ad to unlock)",
        "ad_required_msg": (
            "🎬 <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Daily free limit <b>0</b> set hai — har video <b>watch</b> aur <b>download</b> karne se pehle ek short ad dekhna hoga.\n"
            "📄 <b>Video:</b> <code>{name}</code>"
            "{stream_note}\n\n"
            "♾ Ad-free unlimited access ke liye <b>₹{price} / {days} Days</b> Premium lein!"
        ),
        "ad_required_stream_note": "\n\n▶️ Neeche button dabakar ad dekhein aur video Mini App me play karein, ya <b>Watch Ad &amp; Download</b> se credit earn karein.",
        "limit_reached_msg": (
            "⚠️ <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Aapki aaj ki Free download limit (<b>{limit} files/day</b>) khatam ho chuki hai.\n"
            "📄 <b>File:</b> <code>{name}</code>"
            "{stream_note}\n\n"
            "♾ Unlimited downloads ke liye <b>₹{price} / {days} Days</b> Premium lein!"
        ),
        "limit_stream_note": "\n\n🎬 <b>Free Stream ({quality}):</b>\nNeeche button dabakar aap lowest quality video Mini App me play kar sakte hain.",
        "limit_no_https": "\n\n🎬 Lowest quality stream (<b>{quality}</b>) ready hai, lekin Mini App ke liye server par HTTPS <code>PUBLIC_BASE_URL</code> set hona zaroori hai.",
        "size_limit_exceeded": "⚠️ Ye file <b>{file_size}</b> ki hai, aur aapke plan ka limit <b>{max_size}</b> hai.\n\n2 GB tak ki files ke liye <b>💎 Premium (₹{price})</b> upgrade karein!",
        "telegram_2gb_limit": "⚠️ Ye file <b>{file_size}</b> ki hai, jo Telegram ke 2 GB limit se badi hai.",
        "link_expired": "Ye link expire ho chuki hai. Link dubara bhejein.",
        "not_your_request": "Ye aapki request nahi hai.",
        "folder_title": "Folder / Multi-File Link",
        "folder_hint": "Details dekhne ya download karne ke liye file choose karein:",
        "cancelled": "❌ Action cancelled.",
        "autodel_footer": "\n\n⏳ <i>Note: Ye file {time_label} me chat se auto-delete ho jayegi.</i>",
        "btn_history": "📜 My History",
        "btn_share_video": "🔗 Share Link",
        "btn_send_share": "📤 Share on Telegram",
        "btn_select_all": "☑️ Select All",
        "btn_clear_sel": "⬜ Clear",
        "btn_dl_selected": "⬇️ Download Selected ({count})",
        "btn_watch_ads_batch": "🎬 Watch Ad (+{bonus} Credit | Need {shortfall})",
        "btn_refresh_credits": "🔄 Refresh Credits",
        "btn_renew_now": "💎 Renew Now (₹{price})",
        "btn_clear_history": "🗑 Clear History",
        "history_title": "Watch & Download History",
        "history_empty": "Abhi aapki koi watch ya download history nahi hai.\nKoi bhi Nightheast link bhejein ya Mini App me videos dekhein!",
        "history_cleared": "✅ Aapki history clear ho gayi hai.",
        "batch_credit_line": "💳 <b>Credits Available:</b> {credits} | <b>Selected:</b> {selected}/{total}",
        "batch_shortfall_note": "\n⚠️ <b>Credits Kam Hain:</b> Selected <b>{selected}</b> files ke liye <b>{shortfall}</b> aur credit(s) chahiye (~{ads_needed} ad).\n<i>Ads dekh kar credits earn karein ya neeche kam files select karein.</i>",
        "batch_none_selected": "Kripya kam se kam 1 file select karein.",
        "share_link_card": (
            "🔗 <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🎬 <b>File:</b> <code>{name}</code>\n\n"
            "👇 Is special link ko copy ya kisi ke bhi saath share karein — link kholne par direct yahi video open hogi:\n"
            "<code>{url}</code>"
        ),
        "prem_expiring_soon": (
            "⏰ <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Aapka 💎 <b>Premium Plan</b> <b>{expiry}</b> ko expire hone wala hai!\n\n"
            "Unlimited downloads &amp; 2 GB limit continue rakhne ke liye abhi renew karein."
        ),
        "prem_expired_notice": (
            "🔔 <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Aapka 💎 <b>Premium Plan</b> aaj expire ho gaya hai aur account ab Free plan par hai.\n\n"
            "Wapas Unlimited downloads paane ke liye neeche <b>Renew Now</b> dabayein!"
        ),
    },
    "en": {
        "btn_premium": "💎 Premium (₹{price})",
        "btn_profile": "👤 My Profile",
        "btn_help": "❓ How to Use",
        "btn_support": "🆘 Support",
        "btn_back": "⬅️ Back",
        "btn_home": "🏠 Main Menu",
        "btn_buy_now": "💳 Buy Now (₹{price})",
        "btn_send_ss": "📤 Send Payment Screenshot",
        "btn_cancel": "❌ Cancel",
        "btn_download": "⬇️ Download File",
        "btn_fast_download": "⚡ Fast DL ({quality})",
        "btn_download_all": "⬇️ Download All ({count} files)",
        "btn_watch_miniapp": "▶️ Watch in Mini App",
        "btn_watch_low_miniapp": "▶️ Play {quality} in Mini App",
        "btn_watch_ad_low_miniapp": "▶️ Watch Ad & Play {quality}",
        "btn_watch_ad_play": "▶️ Watch Ad & Play",
        "btn_watch_ad_download": "🎬 Watch Ad & Download (+{bonus})",
        "btn_refresh_preview": "🔄 Refresh",
        "btn_miniapp": "📱 Mini App",
        "btn_earn_bonus": "🎁 Earn +1 Download",
        "btn_upgrade": "💎 Upgrade (₹{price})",
        "btn_verify_fj": "✅ Verify Membership",
        "btn_join_channel": "📢 Join {title}",
        "btn_switch_lang": "🌐 Language: Hinglish",
        "btn_back_folder": "📁 Back to Folder",
        "welcome_default": (
            "Send any <b>Nightheast link</b> or video UUID — the bot will show video details &amp; thumbnail first, "
            "then you can choose <b>Download</b> or <b>Mini App Stream</b>."
        ),
        "plan_premium_line": "💎 <b>ᴘʟᴀɴ:</b> Premium (Unlimited / day)",
        "plan_free_line": "🆓 <b>ᴘʟᴀɴ:</b> Free ({used}/{limit} used today)",
        "plan_ad_required_line": "🆓 <b>ᴘʟᴀɴ:</b> Ad-Supported (Watch ad before every video | Credits: {credits})",
        "max_size_line": "📦 <b>ᴍᴀx ꜰɪʟᴇ ꜱɪᴢᴇ:</b> {size}",
        "banned": "🚫 Your account is banned. Please contact the admin.",
        "maintenance": "🛠 <b>Bot Maintenance Mode</b>\n\nThe bot is currently under maintenance. Please try again later.",
        "fj_title": "Channel Membership Required",
        "fj_body": "Please join the required channel(s) below to use this bot, then tap <b>✅ Verify Membership</b>.",
        "fj_not_joined": "You have not joined all required channels yet.",
        "fj_verified": "✅ <b>Verified!</b>",
        "profile_title": "My Profile & Plan",
        "profile_lang_name": "🇬🇧 English",
        "profile_body": (
            "🆔 <b>User ID:</b> <code>{user_id}</code>\n"
            "📛 <b>Name:</b> {name}\n"
            "🔗 <b>Username:</b> {username}\n"
            "🌐 <b>Language:</b> {lang_label}\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "💠 <b>Plan:</b> {plan_str}\n"
            "📥 <b>Daily Quota:</b> {quota_str}\n"
            "📦 <b>Max File Size:</b> {max_size}\n"
            "📈 <b>Total Downloads:</b> {total_dl} ({total_data})"
        ),
        "lang_switched": "✅ Language switched to <b>English</b>!",
        "help_title": "How to Use",
        "help_body": (
            "1️⃣ Send any <b>Nightheast link</b> or video UUID (e.g. <code>https://nightheast.com/video/UUID ACCESS_CODE</code>).\n"
            "2️⃣ If the admin has set a default access code, you can send just the link.\n"
            "3️⃣ The bot displays the video <b>Thumbnail, Title, Size &amp; Duration</b>.\n"
            "4️⃣ Tap <b>Download File</b> to receive the MP4 on Telegram, or play it in the <b>Mini App</b>.\n"
            "5️⃣ When daily free limit is 0, you must watch a short ad before watching &amp; downloading every video."
        ),
        "premium_already": (
            "✅ Your <b>Premium Plan</b> is already active!\n"
            "📅 <b>Valid Till:</b> {expiry}\n"
            "📦 <b>Max File Size:</b> {max_size}\n"
            "♾ <b>Daily Limit:</b> Unlimited"
        ),
        "premium_offer": (
            "✨ <b>Benefits:</b>\n"
            "• ♾ <b>Unlimited</b> daily Nightheast downloads &amp; ad-free streaming\n"
            "• 📦 Up to <b>{max_size}</b> per file\n"
            "• ⚡ Priority fast server processing\n"
            "• 🎬 Full HD streamable video + thumbnail\n\n"
            "💰 <b>Price:</b> ₹{price} for {days} days (1 Month)\n"
            "👇 Tap <b>Buy Now</b> below to purchase."
        ),
        "upi_not_set": "Admin has not configured a UPI ID yet.",
        "qr_caption": (
            "💳 <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "💰 <b>Amount:</b> ₹{price} ({days} Days)\n"
            "🏦 <b>UPI ID:</b> <code>{upi_id}</code>\n"
            "📝 <b>Note / Remark:</b> <code>{user_id}</code>\n\n"
            "1️⃣ Scan the QR above with any UPI app (GPay / PhonePe / Paytm).\n"
            "2️⃣ After paying, tap <b>📤 Send Payment Screenshot</b> below."
        ),
        "send_ss_prompt": (
            "📸 <b>{title}</b>\n\n"
            "Please send your payment screenshot as a <b>Photo</b> now.\n"
            "<i>Tap Cancel below or send /cancel to abort.</i>"
        ),
        "send_ss_need_photo": "⚠️ Please send your payment screenshot as a <b>Photo</b> (or send /cancel).",
        "ss_received": (
            "✅ <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🆔 <b>Request ID:</b> <code>{req_id}</code>\n\n"
            "⏳ Your screenshot has been sent to the admin for verification.\n"
            "<b>Your Premium will be activated within 10 to 15 minutes!</b> 💎"
        ),
        "fetching_link": "🔍 <b>{title}</b>",
        "fetching_title": "Fetching Nightheast Video...",
        "access_code_missing": (
            "🔑 <b>Access Code Required</b>\n\n"
            "Please include the Nightheast creator access code with the link:\n"
            "<code>https://nightheast.com/video/VIDEO_ID ACCESS_CODE</code>\n"
            "or\n"
            "<code>VIDEO_ID | ACCESS_CODE</code>"
        ),
        "no_active_key": "⚠️ No active API token is configured. Ask admin to turn one ON in /admin.",
        "no_files_found": "❌ No downloadable files were found in this link.",
        "already_downloading": "⏳ You already have an active download in progress. Please wait.",
        "queued": "⏳ <b>{title}</b>\n📄 <code>{name}</code>\nWaiting for a free download slot...",
        "preparing_video": "🎬 <b>{title}</b>\n📄 <code>{name}</code>",
        "stage_download": "Downloading to Server...",
        "stage_fast_download": "Fast Stream Downloading...",
        "stage_upload": "Uploading to Telegram...",
        "preview_card": (
            "🎬 <b>{name}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📦 <b>Size:</b> {size}\n"
            "🎞 <b>Quality:</b> {quality}\n"
            "📺 <b>Stream Qualities:</b> {stream_qualities}\n"
            "⏱ <b>Duration:</b> {duration}\n"
            "💠 <b>Your Status:</b> {quota_status}"
        ),
        "limit_reached_badge": "⚠️ Daily Free Limit Reached ({used}/{limit})",
        "ad_required_badge": "🎬 Ad Required (Watch ad to unlock)",
        "ad_required_msg": (
            "🎬 <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Daily free limit is set to <b>0</b> — you must watch a short ad before every video <b>watch</b> and <b>download</b>.\n"
            "📄 <b>Video:</b> <code>{name}</code>"
            "{stream_note}\n\n"
            "♾ Upgrade to <b>₹{price} / {days} Days</b> Premium for ad-free unlimited access!"
        ),
        "ad_required_stream_note": "\n\n▶️ Tap below to watch an ad &amp; play in the Mini App, or earn a credit with <b>Watch Ad &amp; Download</b>.",
        "limit_reached_msg": (
            "⚠️ <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Your daily Free download limit (<b>{limit} files/day</b>) has been reached.\n"
            "📄 <b>File:</b> <code>{name}</code>"
            "{stream_note}\n\n"
            "♾ Upgrade to <b>₹{price} / {days} Days</b> Premium for unlimited downloads!"
        ),
        "limit_stream_note": "\n\n🎬 <b>Free Stream ({quality}):</b>\nTap the button below to play the lowest quality stream in the Mini App.",
        "limit_no_https": "\n\n🎬 Lowest quality stream (<b>{quality}</b>) is ready, but HTTPS <code>PUBLIC_BASE_URL</code> must be set on the server for Mini App playback.",
        "size_limit_exceeded": "⚠️ This file is <b>{file_size}</b>, which exceeds your plan limit of <b>{max_size}</b>.\n\nUpgrade to <b>💎 Premium (₹{price})</b> for files up to 2 GB!",
        "telegram_2gb_limit": "⚠️ This file is <b>{file_size}</b>, which exceeds Telegram's 2 GB upload limit.",
        "link_expired": "This link has expired. Please send the Nightheast link again.",
        "not_your_request": "This request does not belong to you.",
        "folder_title": "Folder / Multi-File Link",
        "folder_hint": "Choose a file to inspect details & download:",
        "cancelled": "❌ Action cancelled.",
        "autodel_footer": "\n\n⏳ <i>Note: This file will auto-delete from chat in {time_label}.</i>",
        "btn_history": "📜 My History",
        "btn_share_video": "🔗 Share Link",
        "btn_send_share": "📤 Share on Telegram",
        "btn_select_all": "☑️ Select All",
        "btn_clear_sel": "⬜ Clear",
        "btn_dl_selected": "⬇️ Download Selected ({count})",
        "btn_watch_ads_batch": "🎬 Watch Ad (+{bonus} Credit | Need {shortfall})",
        "btn_refresh_credits": "🔄 Refresh Credits",
        "btn_renew_now": "💎 Renew Now (₹{price})",
        "btn_clear_history": "🗑 Clear History",
        "history_title": "Watch & Download History",
        "history_empty": "You have no watch or download history yet.\nSend any Nightheast link or watch videos in the Mini App!",
        "history_cleared": "✅ Your history has been cleared.",
        "batch_credit_line": "💳 <b>Credits Available:</b> {credits} | <b>Selected:</b> {selected}/{total}",
        "batch_shortfall_note": "\n⚠️ <b>Insufficient Credits:</b> Selected <b>{selected}</b> file(s) need <b>{shortfall}</b> more credit(s) (~{ads_needed} ad).\n<i>Watch ads to earn credits or deselect some files below.</i>",
        "batch_none_selected": "Please select at least 1 file.",
        "share_link_card": (
            "🔗 <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🎬 <b>File:</b> <code>{name}</code>\n\n"
            "👇 Copy or share this special link with anyone — opening it jumps directly to this video:\n"
            "<code>{url}</code>"
        ),
        "prem_expiring_soon": (
            "⏰ <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Your 💎 <b>Premium Plan</b> will expire on <b>{expiry}</b>!\n\n"
            "Renew now to keep Unlimited downloads &amp; 2 GB file limit uninterrupted."
        ),
        "prem_expired_notice": (
            "🔔 <b>{title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Your 💎 <b>Premium Plan</b> has expired today and your account is now on the Free plan.\n\n"
            "Tap <b>Renew Now</b> below to restore Unlimited downloads anytime!"
        ),
    },
}


def t(lang: str | None, key: str, **kwargs: object) -> str:
    """Lookup localized string for `hinglish` or `en` with format args."""
    chosen = normalize_lang(lang)
    table = _STRINGS[chosen]
    template = table.get(key) or _STRINGS["hinglish"].get(key) or key
    return template.format(**kwargs) if kwargs else template
