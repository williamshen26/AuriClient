# Hey Auri Client for Home Assistant

Hey Auri Client connects Home Assistant to [Auri](https://hey-auri.com), a cloud voice assistant. You talk to Auri through Home Assistant's Assist, by voice or text. Auri works out what you want in the cloud, and the actions on your devices run locally in your Home Assistant.

The integration adds three things to Home Assistant:

- **A conversation agent** for Assist.
- **Hey Auri Cloud STT**: streaming speech-to-text.
- **Hey Auri Cloud TTS**: streaming text-to-speech with two voices.

## Features

- **Device control**: lights (on/off, brightness, color), covers and blinds (position, tilt), climate (temperature, humidity, fan and HVAC mode) and media players (power, playback, volume, mute, shuffle, source and app switching). TVs can be woken with Wake-on-LAN.
- **Music** via [Music Assistant](https://music-assistant.io): search and play, and move what's playing to another speaker. Volume and mute work whether music is playing or not: a Music Assistant player only passes them on while it plays, so Auri sets the speaker it plays on first, then the player to match. The two are paired by the device's MAC address, which Music Assistant and Home Assistant both know; a device on two networks pairs once its other MAC is added with `hey_auri_client.assign_mac`.
- **Everyday skills**: weather forecasts, calendar events, shopping list, timers, alarms, sticky notes, and creating and editing automations. Before changing or explaining an automation, Auri reads its triggers, conditions and actions. Some automations Home Assistant would save can never work: a light action on a switch, or a device the home doesn't have. The client sends those back to Auri to fix and saves nothing.
- **Pictures**: "show me a picture of a sperm whale" finds a real photo on Wikipedia or Wikimedia Commons, with its credit; "draw me a dragon eating pizza" draws one (5 drawings a home a day); "show me the front door" shows a camera; "show me a video of sperm whales" links to one on YouTube. Every photo and drawing is kept on the hub. See [Pictures](#pictures).
- **Stickers**: now and then, a reply in the Hey Auri chat or Home Assistant's web Assist dialog comes with one of Auri's own 16 stickers above it, such as a laugh after a joke, a hug for a hard day, a moon for good night, or a salute for a command carried out. They have no words, so they suit every language. They're never spoken, and satellites and the phone apps' own Assist screens don't get them.
- **Chat with Auri and send photos**: the **Hey Auri** page in the sidebar is a chat with Auri that works in a browser and in the Home Assistant apps. Attach photos with the paperclip (the camera or gallery on a phone), or paste or drop them: "what plant is this?", "add what's on this recipe to the shopping list", "put this on a sticky note". Type or talk: Auri answers what you say aloud. See [The Hey Auri chat](#the-hey-auri-chat).
- **Long-term memory** (optional, owner mode): Auri remembers facts, preferences and past conversations in your own PostgreSQL database, and can keep a readable copy in an Obsidian vault. See [Memory](#memory).
- **Places and rides**: search for places, get directions, and request Uber ride links. Links arrive by text message or on the [session QR page](#session-qr-code). In mainland China they open Amap instead (see [Homes in mainland China](#homes-in-mainland-china)).
- **Guest mode** for short-term rentals: answers guests' questions from the details you enter (check-in and check-out, Wi-Fi, parking, house rules and more) and can notify you.
- **42 languages**: say "speak Spanish to me" and Auri switches both listening and speaking.
- **Personalities**: Auri, Tovi, Glen or Brigg, chosen on your dashboard at hey-auri.com.
- **Quick confirmations**: simple device commands get an immediate spoken "OK" instead of waiting for a full reply.
- **Hands-free follow-ups**: when Auri expects an answer, such as a question or the next step of a recipe, it keeps listening, so you don't repeat the wake word. See [Keeping the mic open](#keeping-the-mic-open).
- **Off-site backups**, if you want them: a **Hey Auri** backup location in Home Assistant, kept in Canada, so a hub that fails can be restored on a new one. Your choice on your dashboard at hey-auri.com. See [Off-site backups](#off-site-backups-the-hey-auri-location).

## Requirements

- An Auri account from [hey-auri.com](https://hey-auri.com). Your dashboard there shows the **Client ID** and **Client secret** you need.
- Home Assistant with [HACS](https://hacs.xyz/docs/use/) installed.
- Optional:
  - A PostgreSQL server with pgvector for [memory](#memory).
  - [Music Assistant](https://music-assistant.io) for music.
  - A voice satellite, such as Home Assistant Voice Preview Edition, for hands-free use.
  - The [Wake on LAN](https://www.home-assistant.io/integrations/wake_on_lan/) integration for turning on TVs.

## Installation

1. **Create your Auri account** at [hey-auri.com](https://hey-auri.com), and confirm your email with the code it sends. After you finish checkout (or redeem an invitation code), your dashboard shows your Client ID and Client secret. You can come back to the dashboard to see them at any time.
2. **Install HACS** if you haven't already ([guide](https://hacs.xyz/docs/use/)).
3. **Download Hey Auri Client**: in HACS, search for **Hey Auri Client** and select **Download**. If it doesn't appear, first add `https://github.com/williamshen26/AuriClient` as a custom repository with the type **Integration**.
4. **Restart Home Assistant.**
5. **Add the integration**: go to **Settings → Devices & services → Add integration**, search for **Hey Auri Client**, and enter:
   - **Client ID**: from your dashboard.
   - **Shared secret**: the **Client secret** from your dashboard.

> Setup checks the Client ID and Shared secret with the Auri cloud, and stops with an error if they aren't accepted or the account isn't active. It also gives a new account its first [session page](#session-qr-code).

## Set up a voice assistant

1. Go to **Settings → Voice assistants** and add a new assistant, or edit an existing one.
2. Set **Conversation agent** to **Hey Auri Client** (or the name you gave the integration).
3. Turn off **Prefer handling commands locally** so that every request goes to Auri.
4. Set **Speech-to-text** to **Hey Auri Cloud STT** and **Text-to-speech** to **Hey Auri Cloud TTS**. Both are recommended, because Auri's language switching works through them.
5. Choose a voice: **Auri** (female) or **Glen** (male). The voice choice appears when the assistant's language is English. Other languages use the Auri voice.
6. Save.

Auri can only see and control entities that are exposed to Assist. Choose them under **Settings → Voice assistants → Expose**.

### Keeping the mic open

When Auri expects an answer right away, it keeps listening, so you don't need the wake word. That happens when it asks you something, such as "Which light, the kitchen or the hall?", when it offers a choice or a next step, or in a back-and-forth, such as a recipe step by step. Auri decides this with each reply. This works on a satellite built on ESPHome, such as Home Assistant Voice Preview Edition, and in the Home Assistant app and web UI. Wyoming satellites always wait for the wake word.

- **Nobody answers:** the satellite goes back to waiting for the wake word.
- **Device commands** ("turn on the light", answered "OK") never keep listening.
- **Speech that wasn't meant for Auri:** if what's heard while it listens isn't said to Auri (people talking to each other, a TV), Auri doesn't answer, and the satellite goes back to waiting. Those words aren't kept, in the conversation or in memory.
- **At most 10 in a row:** after 10 answers in a row without the wake word, Auri waits for the wake word again. Saying it continues the same conversation.
- **Interrupting Auri:** say the wake word during a reply. The stock Voice Preview Edition firmware only stops the reply; firmware that also starts listening takes your new request in one go ("Hey Auri, write it on a sticky note"). Talking over Auri without the wake word isn't supported: on a Voice Preview Edition, the speech detector hears Auri's own voice almost as surely as yours, so the satellite can't tell you apart.
- **The wake word:** Home Assistant doesn't tell Auri how a request started. A satellite whose firmware fires `esphome.auri_wake_word` when you say the wake word or press its button tells Auri that the next request is yours. Auri always answers it and starts the count over. Without that event, a request in the 2 minutes after a reply that kept listening is treated like an answer: Auri still answers anything said to it.

## Owner and guest mode

Choose the mode on your dashboard at hey-auri.com:

- **Owner**: everything described above, including automations and [memory](#memory). Only Home Assistant administrators can add, change or remove automations through Auri, as in Home Assistant itself: Auri doesn't offer it to a signed-in user who isn't one. Requests from a voice satellite have no signed-in user, and can.
- **Guest**: for rental guests.
  - Automation editing is turned off, and Auri never uses what it remembers about your household. Guests get memory of their own only if you turn on [guest memory](#guest-memory); otherwise nothing they say is saved.
  - Auri answers questions using the [Guest options](#options) and can send you a notification.
  - If you've filled in **Local recommendations**, Auri suggests those places before searching.
- **Automatic**: for a home you live in and rent out sometimes. Auri switches by itself.
  - **Guest mode** applies while a booking is on (from check-in until an hour after check-out), and whenever nobody from your household is home.
  - **Owner mode** applies when you're home between bookings.

  So cleaners, contractors and other visitors who come while you're out never get owner mode.

  It needs two things in Home Assistant:
  - **your bookings**, from a [booking calendar link](#bookings-from-your-calendar) or typed into the Guest options;
  - **at least one household member's phone sharing its location with Home Assistant**, for example through the Home Assistant companion app, so the household member's person shows as home.

  Without a tracked phone, Auri stays in guest mode between bookings. A person whose login is marked **Not a person** under **Who uses each login** doesn't count. If such a person has a phone tracked (say your phone app signs in as Admin), a Repairs notice asks who uses that login, so your phone counts as yours. A home that's only ever rented out doesn't need Automatic: keep it on Guest.

### Bookings from your calendar

Instead of typing in each booking, give Auri your listing's calendar link, and it fills in the booking ID, check-in and check-out by itself.

1. **Copy the link.** On Airbnb, go to **Calendar → Availability → Connect calendars → Export calendar** and copy the link. Any other iCal link works too (VRBO, Booking.com or a property-management tool).
2. **Paste it** into **Booking calendar link** under **Configure → Booking calendar**.
3. **Set your usual times.** On the same page, check **Usual check-in time** and **Usual check-out time** (15:00 and 11:00 by default).

From then on:

- **Checks:** Auri reads the calendar every 30 minutes, so a same-day booking shows up in time.
- **Changeover:** a booking stays in the Guest options until an hour after its check-out, so guests who leave late still have their details and guest memory. Then the next booking takes over, even when the next guests arrive the same afternoon.
- **What the calendar fills in:** Airbnb's calendar has dates and a reservation code, but no guest name, number of guests, phone number or times.
  - Times come from your usual check-in and check-out times, for every booking.
  - Auri asks the guests their name (see [The guest's name](#the-guests-name)).
  - When a new booking takes over, the guest name, count, phone number and notes are cleared, because they belonged to the last guests. Fill them in if you like. Calendars that include names, such as some property-management tools, fill them in for you.
- **In the Guest options:** while there's a link, the Booking ID, Check-in and Check-out fields are hidden, because the calendar decides them. The form shows the booking the calendar filled in instead. The guest name, count, phone number and notes stay yours, and within the same booking they're kept. An extended stay moves check-out without starting guest memory again.
- **Changing the link:** a new link starts afresh. The booking the last link filled in is replaced right away by the new calendar's, or cleared if the new calendar has nothing coming. A booking you typed in yourself that's under way when you first add a link stays until it ends.
- **Cancellations:** a booking cancelled before check-in is replaced by the next one. A stay that has started is never cut short, even though Airbnb's calendar stops listing it once it begins.
- **Ignored:** dates you've blocked on Airbnb.
- **Problems:** if the calendar can't be read (for example after you reset the link on Airbnb), the Guest options keep the last booking, and after 6 hours Home Assistant shows a notification.

The **Auri Guest Stay** sensor (`sensor.auri_guest_stay`) shows `none`, `upcoming`, `staying` or `checked_out`, with the booking, the guest's name, the next booking, and when the calendar was last read. It also follows bookings you type in, so you can build automations on it, such as heating on before check-in or eco mode after check-out.

The link shows when your home is empty, so keep it private. Auri never writes it to its logs, and doesn't keep the phone digits Airbnb includes in the calendar.

### The guest's name

Airbnb's calendar doesn't include the guest's name. When **Guest name** in the Guest options is empty, Auri asks the guests.

- **When:** the first time a guest talks with Auri after check-in, Auri helps with whatever they asked, then asks their name ("By the way, may I ask your name?"). On a voice satellite, it keeps listening for the answer. A device command Auri only answers "OK" to doesn't count.
- **What it keeps:** the answer, for that booking only. Auri greets the guests with it, and with [guest memory](#guest-memory) on, it's one of the guests staying. A guest can correct it ("actually, it's Sara").
- **Once a booking:** if the guest would rather not say, or talks about something else, Auri doesn't ask again during that booking. The next booking starts without a name, and its guests are asked.
- **Your name wins:** a name you type in **Guest name** is always used, and then Auri doesn't ask. The Guest options show the name the guests gave, and so does the `guest_name` attribute of `sensor.auri_guest_stay`.
- **Not asked:** in owner mode, and in conversations an automation starts.

It works the same for bookings you type in: leave **Guest name** empty.

### Home issues, and problems guests report

**Home issues** is the list of what needs fixing in your home, with photos and videos. It's a page in Home Assistant's sidebar, **Home issues**, for administrators only: Home Assistant hides it from every other login, a guest tablet's included. Hey Auri Client keeps the list itself, so it isn't a to-do list in Home Assistant's To-do panel, and Assist never sees it. It's never emptied between stays: mark things fixed as you fix them.

- **On the page:** open problems first, each with its room, who reported it and when, and its photos and videos; fixed ones folded underneath. Add a problem yourself, change one, add a note, mark it fixed or reopen it, or delete it.
- **Photos and videos:** add them from your phone's camera or gallery (or drag them in on a computer).
  - **Photos** are shrunk to at most 2,048 pixels across and saved without their location or camera details, under `/config/hey_auri_client/issues`, which is in your backups.
  - **Videos** are sent in pieces and re-encoded on the hub so they play in every browser, at most 1,280 pixels across and one minute long (a longer one is cut, and the page says so). They're kept in your media folder (`/media/hey_auri/issues`), which our hubs leave out of backups, like walkthrough videos.
  - **Kept with the problem,** also once it's fixed (evidence for a damage claim), until you delete it.
- **On the Home dashboard:** a Home issues card shows what's open to administrators, and nothing to anyone else or in guest mode. Tap a problem to open it.
- **Ask Auri** in owner mode: "what did the guests report?", "add the squeaky door to the issues list", "the shower is fixed".

When guests tell Auri something in the home is broken, not working, missing or damaged ("the TV won't turn on", "the shower keeps dripping", "we broke a glass"), it goes on Home issues:

- **During the stay:** Auri helps first (is the TV on the right input?). If it's still a problem, Auri adds it to the list, with any photos the guest sent of it in the Hey Auri chat, and tells the guest it'll pass it on to the host. Those photos stay with the problem after the stay's other pictures are erased. Urgent problems (a leak, no heat or hot water, a door that won't lock, no power, anything unsafe) reach your phones at once.
- **At check-out:** from 6 pm the evening before check-out, the first time a guest talks with Auri, Auri asks once: "Before you go, was anything broken or not working I should pass on to the host?" (instead of their name, if it hadn't asked that yet). Not in conversations an automation starts.
- **Between stays:** before the next guests' check-in, whoever talks to Auri in guest mode isn't those guests (a cleaner, say, or you while Automatic mode thinks nobody's home). A problem they report says "Reported between stays, before the Dec 23–27 stay", isn't in that stay's notification and isn't blamed on its guests, and every one reaches your phones at once, while there's still time to fix it before they arrive.
- **After the stay:** with [guest memory](#guest-memory) on, just before the stay's guest memory is erased, Hey Auri reads the stay's conversations once and adds problems the guests mentioned but didn't report ("the dishwasher didn't clean anything"). If a problem from an earlier stay comes up again, its item says so. Then your phones get one notification with what the stay added; nothing when it added nothing.
- **What an item says:** the problem in a few words in your home's language (Home Assistant's), whatever language the guest spoke, and in its notes the room, whether the guests reported it during the stay, at check-out or only mentioned it, and the stay's dates and booking code. Never quotes or anything else from the guests' conversations.
- **Only your household:** Auri never shows the list to guests and never tells them what's on it, even when they report something that's already there.
- **From an earlier test version:** a hub that had the Local To-do "Home Issues" (before 0.3.0) gets its items moved into Home issues once, and that to-do list removed.
- **Notifications** go to the phones with the Home Assistant app (but Auri support's, and those on a login marked **Shared** under **Who uses each login**), and appear under Home Assistant's notifications. With no phone, they go to your `notify.notify` if you have one.

#### Fix for me

Hey Auri can get problems on Home issues fixed for you. On the page, press **Fix for me**, tick the problems (or press **Fix for me** on one problem), and check what Hey Auri gets before you send it:

- **What's sent:** each problem's words, room and details, and the photos and videos you leave in (tap one to leave it out). Not who reported it or when: guests, stays and booking codes stay on your hub.
- **How the repair company reaches you:** your name, a phone or an email, and the home's address. The page fills them in from last time.
- **What happens next:** Hey Auri's staff choose a repair company and email it the problems, with a link to a page showing the photos and videos. The company contacts you to quote and book a time. The quote, the work and payment are between you and the company.
- **Statuses** on each problem, and in the page's **Repairs** tab: waiting for Hey Auri, sent to a company (with its name and phone), booked (with the date), being fixed, fixed, or cancelled, with each change and who made it. Your phones hear every change Hey Auri or the company makes. When the company says it's done, the problem is marked fixed.
- **Your buttons:** **Cancel the repair** until it's booked, **It's fixed** once it's under way, and **Reopen the repair** after it's fixed or cancelled. A problem being fixed can't be deleted.
- **Kept by Hey Auri:** the request for two years; its photos and videos until staff close it, and 120 days at most. See the [privacy policy](https://hey-auri.com/privacy.html).

## Options

Go to **Settings → Devices & services → Hey Auri Client → Configure**.

**General**

| Option | Description |
|---|---|
| Request timeout (seconds) | How long to wait for the Auri cloud (1–300, default 30). |
| STT default language | The language Auri listens and replies in. Auri changes it for you when you ask to switch languages. |
| TTS stream endpoint | Advanced. Leave it at the default. |

**Guest** (used in guest mode)

| Option | Description |
|---|---|
| Booking ID, Guest name, Check-in, Check-out, Guest count, Notes | Details of the current booking. Booking ID, Check-in and Check-out are hidden while there's a booking calendar link. Leave Guest name empty and Auri asks the guests (see [The guest's name](#the-guests-name)). |
| Guest phone number | US and Canada numbers only (`+16045551234` or `6045551234`). Used to text ride links to the guest. |
| Check-in, Check-out, Wi-Fi, Parking, Trash disposal and Host contact instructions; House rules | What Auri tells guests when they ask. |
| Property knowledge | Where things are and how to use them, for example where the spare towels are. |
| Local recommendations | Your favorite places nearby. Auri suggests these before searching. |
| Let guests use memory | Off by default. Gives guests a memory of their own for the stay. See [Guest memory](#guest-memory). |
| Reset guest memory | Tick and save to erase guest memory and start it again from the guest details. |

**Booking calendar** (optional)

| Option | Description |
|---|---|
| Booking calendar link | Your listing's calendar link. With it, the booking ID, check-in and check-out in the Guest options fill in by themselves. Clear it to enter bookings yourself. See [Bookings from your calendar](#bookings-from-your-calendar). |
| Usual check-in time, Usual check-out time | Used for every booking, because Airbnb's calendar gives dates but no times (15:00 and 11:00 by default). |

**Memory** (optional)

Connects Auri's long-term memory to your PostgreSQL database. See [Memory](#memory) for the options.

**Who uses each login** (with memory)

Who uses each Home Assistant login: its own person, someone else, Shared, or Not a person. See [Who is speaking](#who-is-speaking).

**Auri support** (homes Auri set up)

The Home Assistant account Auri support signs in with. Each time it signs in, the household is told, in Home Assistant and on the phones with the Home Assistant app, and each sign-in ends by itself 12 hours later. See [Auri support's account](#auri-supports-account). Until something is chosen here, the account whose username is `support` counts as Auri support's: choose None if Auri didn't set up your Home Assistant and you have an account with that name.

**Metrics** (optional)

Sends the response time of each request to the Auri cloud to your own InfluxDB 1.x server. Fill in the host, port (default 8086), database, username, password, measurement name (default `saas_request_latency`), and whether to use SSL.

## Memory

With memory set up, Auri remembers what your household tells it in owner mode: facts ("Mia's piano lesson moved to Thursday"), preferences, decisions and plans, a short summary of each day, and the past week's conversations. It uses them to answer ("When is Mia's piano lesson?", "What did we decide about the trip?") and to serve you better without being told again.

Everything is stored in a PostgreSQL database you run. The Auri cloud doesn't keep any of it (see [What is sent to the Auri cloud](#what-is-sent-to-the-auri-cloud)). Without a database there's no memory: Auri works as before and says it can't remember things.

### What you need

PostgreSQL 13 or newer with the [pgvector](https://github.com/pgvector/pgvector) extension, version 0.5 or newer (0.8 or newer recommended).

- **Home Assistant OS**: install the **TimescaleDB** app (add-on), which includes pgvector. Its host name is `77b2833f-timescaledb`.
- **Home Assistant Container**: run the `pgvector/pgvector:pg17` image.
- **Home Assistant Core**: Home Assistant OS and Container include the PostgreSQL driver, but a Core install needs it in Home Assistant's virtual environment: `pip install psycopg2-binary`.

Create a database and a user for Auri. Connect as an administrator and run (in `psql`; `\c auri` switches to the new database):

```sql
CREATE ROLE auri LOGIN PASSWORD 'choose-a-password';
CREATE DATABASE auri OWNER auri;
\c auri
CREATE EXTENSION IF NOT EXISTS vector;
```

Auri creates its own tables, in a schema called `auri_memory`. Use one database for each Home Assistant.

### Set it up

Go to **Settings → Devices & services → Hey Auri Client → Configure → Memory**, turn on **Enable long-term memory**, and fill in:

| Option | Description |
|---|---|
| PostgreSQL host, port, database name, username, password | Where the database is. The form starts with port 5432 and the database and username `auri` from the SQL above, and on Home Assistant OS with the TimescaleDB app's host; only the password is yours to fill in. After saving, leave the password empty to keep the saved one. |
| SSL mode | `prefer` by default. Use `require` or stricter when the database is on another machine. |
| Obsidian vault folder | Optional. See [Obsidian copy](#obsidian-copy). The form starts with `/share/AuriVault` when that folder is already set up as described there, and empty otherwise. |
| Include private memories in the vault copy | Off by default. |
| A day ends at (hour) | 4 by default: talk after midnight counts toward the day before. |
| Keep the conversation archive for (days) | 365 by default; 0 keeps it forever. |
| Share memories within the household | Off by default. See [Who is speaking](#who-is-speaking). |

Saving tests the connection without changing anything, and tells you what's wrong if it can't be used: wrong password, no pgvector, a user without the rights to enable pgvector or create the schema, and so on. With more than one Home Assistant login, the first save then asks who uses each one (see [Who is speaking](#who-is-speaking)). The **Auri Memory** sensor (`sensor.auri_memory`) then shows `enabled`.

The password is stored in Home Assistant's configuration, like the passwords of other integrations.

### How Auri learns

- **During a conversation**, Auri gets a short profile of important facts about the speaker and the household, plus notes that match what was said. It can also look further back. These lookups happen in Home Assistant, in a fraction of a second. A day's summary or conversation is shown in full when you ask about that day ("what did we do yesterday?"). Otherwise Auri gets only the start, such as the summary's first few sentences, because what that day decided or planned is also kept as memories of their own.
- **In other languages**, the notes work the same way, by meaning. Memories are written in English, so a message in another language can't match their words. Home Assistant asks the cloud for the message's search key (an embedding) and adds the memories closest in meaning to the notes. That adds about 0.4 seconds to the message. Short replies skip it, and if the cloud is slow, Auri answers without those notes. With **STT default language** set to English, any message in Latin letters counts as English, except in guest mode. With another language set, or in guest mode (guests may not speak the household's language), a message in Latin letters counts as English when enough of its words are English.
- **When you ask** ("remember that…", "Mia doesn't eat pork anymore"), Auri saves it right away. A correction ("Mia's piano lesson moved to Thursday") replaces the old memory right away too; the old version is kept as history.
- **Every night**, about 15 to 25 minutes after the day ends, the day's conversations are sent to the Auri cloud to be summarized. Auri keeps:
  - a summary of the day;
  - the day's conversations, for a week;
  - the facts and preferences it learned.

  A new fact either adds to what Auri knows, replaces what changed, or confirms it. The old version is kept as history. Whether it's replaced or said again, at night or in conversation, a memory keeps the higher importance and the stricter privacy of the two, so an allergy said again casually is still critical and private. What Auri saves when you ask, and what was imported from an earlier version, goes through the same comparison once, the night after: when another memory already says all of it, it's retired (kept as history) in favour of that one. Nothing is rewritten, and of two that say the same, one always stays. If Home Assistant was off, missed days (up to a week back) are processed after it starts. A day that fails is tried again on later runs, up to three attempts in all.

Appointments with a date or time go in your calendar, after Auri checks with you, even when you say "remember…". If you mention one in passing, Auri offers once to add it. Without a calendar, or if you'd rather not, Auri keeps them in memory. Things that repeat ("piano every Thursday") are kept in memory as routines, because Auri can't add repeating events to the calendar, and they don't expire. When you ask what's coming up, Auri checks both the calendar and memory.

Appointments and plans in memory are saved with their actual date ("this Thursday" becomes Thursday 2026-10-15), so they still point at the right day weeks later. Once the date has passed, Auri treats them as past, and 14 days after it stops using them.

Auri never stores passwords, codes, or card or account numbers, and removes them from conversations before they're saved. Short device commands ("turn off the lights") and requests from automations aren't learned from.

### Who is speaking

When you use Assist while signed in to Home Assistant, Auri knows who you are. Voice satellites can't tell who is talking, so from a satellite:

- facts about the household or a named person ("the bins go out on Tuesday", "Mia's piano lesson moved to Thursday") are saved as they are;
- for something personal ("remember I like oat milk"), Auri asks "Who should I remember this for?", once per conversation, and remembers your answer for the rest of it.

People and pets don't have to be in Home Assistant to be remembered: "remember Lillian likes candy" is saved about Lillian, and Auri learns your pets from what you say. Say who someone is the first time ("my girlfriend Lillian likes candy", "our dog Biscuit is allergic to chicken"), so Auri can also answer questions that don't use their name. A pet added to Home Assistant as a person (for example to track its collar) is treated as a person.

**One name, two spellings.** Speech-to-text can spell a name differently from one time to the next (Cleo, then Clio), and Auri then knows two pets where there's one. It won't decide that on its own, because they could be two pets. So when two pets, or two people who aren't both in Home Assistant, have names a letter or so apart, a notice under **Settings → Repairs** asks once: the same one, and how it's spelled, or two? A name saved before Auri knew it was a pet or a person ("remember Cleo is our dog") counts too, from four letters; stored twice exactly the same way, it's simply merged, without asking. The same one keeps both spellings, so either finds everything Auri knows about it. "Two" isn't asked again, and "Not sure yet" leaves it for later. A name the nightly run learns later can bring the notice back, for that pair.

**A name in two languages.** Speech-to-text is told the names of your household's people and pets with every voice request, so it writes them the way you do. It's given each name only as written in Home Assistant, though: when someone says "莉莉安" in a Chinese sentence, it writes Chinese characters and has to guess which ones (维维安, 威威安 or 薇薇安). The other name, as a Home Assistant alias of the person, fixes that: Auri then sees "Lillian (also 莉莉安)" in the household, and speech-to-text gets both spellings. Aliases are under **Settings → Devices & services → Entities**: open the person (for example `person.lillian`), the gear, then **Voice assistants → Aliases**.

You don't have to know which names your household uses. After each nightly run, the memory model looks once at each new name memory picked up and says whether it may be a household member's name in another language or script, or a nickname (莉莉安 or Lily for Lillian, 饼干 for a dog called Biscuit). Those pairs join the **Settings → Repairs** notice above. Answer "the same" for a person in Home Assistant, and Auri adds the other name to their aliases there, where you can see it, and remove it if you'd rather speech-to-text and Auri's household list didn't use it. Memories already saved under that name stay with the person. An alias you type there yourself counts too: memory finds the person by it as soon as it's saved. A pet's other names are kept in memory, as above.

**Words speech-to-text keeps getting wrong.** When Auri didn't catch a voice request and you said it again, corrected it, or answered yes to "did you mean …?", the nightly run notices what speech-to-text wrote and what you meant (say "瓦登达" for "把灯打开"), in any language, and remembers the pair. The next time speech-to-text writes those exact words on a voice request, Auri gets the words you meant instead and does that the first time. It asks first before opening a door, gate or garage door that way. Typed messages are never changed. A pair lasts 180 days from the last time it was used or learned again. If one turns out wrong, correct Auri as usual: the night after, the pair is replaced, or dropped if the words were right after all. The pairs are listed in the Obsidian copy under "Heard wrong (speech-to-text)".

When you're signed in, Auri takes you to be the person your login is linked to in Home Assistant. If someone else uses a login (you test with the admin account, say), or the household shares one, like a wall tablet, set that in the integration's options under **Who uses each login**. A login's own person isn't listed as a household member when you set the login to someone else. A shared login is treated like a voice satellite. Mark a login a service uses, such as Zigbee2MQTT's MQTT login, as **Not a person**, so its person isn't listed as a household member. You don't need to delete it in Home Assistant: deleting a person there also deletes its login.

Auri asks about this once:
- **When you turn memory on** with more than one login in Home Assistant, the **Who uses each login** question comes right after the memory settings, and both are saved together.
- **If memory was already on,** a notice under **Settings → Repairs** asks instead, when a login looks like a service's. A login added later that looks like one brings the notice back.

Logins whose name looks like a service's or a device's (admin, MQTT, Node-RED, Frigate, a kiosk or wall tablet, and so on) start as **Not a person**. If one of them is someone's own login, choose their person before you save.

Memories about health, money, contact details and birthdays are marked **private**: Auri uses them only for the person they're about.

On a voice satellite, Auri doesn't know who is talking, so it doesn't use memories about any one person. If nobody in your household minds, turn on **Share memories within the household** in the Memory options. Auri then uses the important memories about everyone, private ones included, whoever is speaking. For example, "can I have milk?" from a satellite gets a reminder that Mia is lactose intolerant, in case it's for Mia. Anyone near a satellite could hear them, visitors too.

### Forgetting

Say "forget that…" and Auri stops using the memory right away, along with saved conversations about it. Daily summaries that mention it are rewritten the next night, in the Obsidian copy too. Forgotten memories stay in the database, marked as forgotten, but they're never used again, and Auri doesn't learn them again unless someone says them again on a later day.

### Guest memory

When you rent your home out, guests can have a memory of their own. Turn on **Let guests use memory** in the Guest options (Memory has to be set up). In guest mode, Auri then remembers what guests ask it to, learns from their conversations each night, and uses what it knows during the stay, as it does for you. It's kept in its own schema, `auri_guest_memory`, in the same database:

- Guests never get your memories, and you never get theirs: each mode only uses its own.
- It starts with the guest details from the Guest options: the guest's name, the number of guests, check-in and check-out, and your notes (a line that looks like a password or code is left out). Property information such as Wi-Fi or house rules isn't copied; Auri reads it from the Guest options when asked.
- As in yours, what guests ask Auri to remember, and the guest details it starts with, are compared once, the night after, with what it already knows, so a fact kept twice in other words is kept once.
- It's erased completely an hour after check-out, so guests who leave a little late can still use it. From then until the next guests' check-in, it's closed: Auri remembers nothing in guest mode and keeps nothing said to it, even once the next booking is in the Guest options. Whoever talks to Auri between stays (a cleaner, or you while Automatic mode thinks nobody's home) isn't those guests. If the database can't be reached at that moment, the erase happens at the next check, within 15 minutes of it coming back.
- It starts again from the guest details at the check-in of a new booking ID (or a new check-in, if you don't use booking IDs). Guests who arrive early are remembered from their check-in time. With a [booking calendar link](#bookings-from-your-calendar), the next booking is entered by itself an hour after each check-out. If you type bookings in, enter each one after the previous guests have left. To start again yourself, tick **Reset guest memory** and save; between stays this erases it but doesn't reopen it. Turning guest memory off erases it too.
- Guests don't sign in. When the Guest options are for a single guest whose name Auri knows (yours, or the one the guest gave), what they say about themselves is saved for them; with more, Auri asks who it's for, once per conversation.
- Plans guests ask Auri to remember ("we have a dinner reservation Friday at 7") stay in guest memory and aren't added to your calendar, unless a guest asks for a calendar event.
- It's never copied to Obsidian.

Guest memory is stored in your database until it's erased, so you could read it. Let guests know the home has an assistant that can remember things during their stay. Home Assistant backups made during a stay include it.

### Obsidian copy

Set **Obsidian vault folder** to your vault's folder, for example `/share/AuriVault`, and every night Auri writes into it:

- `Auri/Daily/YYYY-MM-DD.md` with the summary of each day;
- `Auri/Memory.md` with everything it currently remembers, grouped by person and subject.

It's a copy for reading: the database stays the source, and edits made in the vault aren't read back. Home Assistant must be allowed to write to the folder, so add it to `configuration.yaml` and restart:

```yaml
homeassistant:
  allowlist_external_dirs:
    - /share/AuriVault
```

A folder inside `www`, which Home Assistant serves without a login, is refused.

### Old saved preferences

Earlier versions saved preferences in `www/user_data`, a folder Home Assistant serves without a login. This version moves those files to `.storage/hey_auri_client_legacy_user_data` on startup and shows a notification. Once memory is set up, each file is imported as preferences of the person it belongs to. A file whose name doesn't match exactly one Home Assistant user is left out, and the notification lists it.

The old tool could rate a preference at most important (4 of 5), and never private. So the nightly run rates each imported preference once, by the rules it uses for what it learns: an allergy or a health fact can become critical (5), and health facts, birthdays and contact details become private. A rating only goes up, and a preference only becomes private, never the reverse. To do it at once, run `hey_auri_client.run_memory_job` without a date.

## Session QR code

The session QR code gives guests (or you) a page on their phone that lists the links Auri shares, such as Uber ride links and map locations. Each one has a button that opens it in its app: **Open Uber**, **Open Google Maps** or **Open Amap**.

- Each stay gets its own page: a new session starts at check-in and again at check-out (from the stay in Guest Settings, whether typed in or from the booking calendar), so a past guest who kept the old page doesn't see where later guests go. If Home Assistant was off at that moment, it starts one when it next starts. The `stay` attribute of `sensor.session_link` shows which stay the page is for.
- The **Refresh Session** button (`button.refresh_session`) starts a new session with a new page at any time. Links shared after that go to the new page, and every link expires after 7 days.
- The **Session Link** sensor (`sensor.session_link`) holds the current page address. Your account gets its first page when you add the integration, and the sensor shows it from the start. If it can't reach the Auri cloud then, it shows `https://hey-auri.com` until it next starts or you press Refresh Session.

To show the code on a dashboard, add the bundled card. It loads automatically and appears in the card picker as **Auri Session QR Code**:

```yaml
type: custom:auri-session-qr-card
entity: sensor.session_link
placeholder: Waiting for a session…  # optional
```

### Homes in mainland China

Uber and Google Maps don't work in mainland China, so there Auri's links open **Amap** (高德地图), the most used map app in China:

- **A place** is a pin in Amap.
- **A ride** is an Amap route from where the guest is to the destination. No ride service in China lets another app start a booking, so the guest opens the route in Amap and taps **打车** to book. Amap books through partner ride companies, Didi among them. To use the Didi app instead, **Copy address** on the session page copies the destination's name and address.
- **Names and addresses** are in Chinese, as Amap, Didi and drivers read them, whatever language Auri speaks.
- **Directions:** Auri still says how long a drive or a walk takes. For public transit, which Auri can't look up in mainland China, it puts an Amap route on the session page instead.
- **Text messages** only go to US and Canadian numbers written with +1, so a Chinese mobile number gets none; the link is on the session page.

This happens by itself when Home Assistant's country is China (**Settings → System → General**, called **Home information** in newer versions, then **Country**). Moving the home's location doesn't change the country. To choose either way, use **Rides and maps** on your Hey Auri dashboard: **Automatic**, **Uber and Google Maps**, or **Amap (China)**. Hong Kong, Macau and Taiwan keep Uber and Google Maps.

## Messages from Hey Auri

Now and then Hey Auri has something to tell you, such as planned maintenance or that your Hey Auri Client is out of date. Auri passes it on at the end of a normal reply, in its own words and your language, for example: "It's 12:45. By the way, Auri will be down for maintenance tomorrow from 11 PM to 1 AM."

- At most one message every 5 hours, never between 21:00 and 08:00 your time, and never in a reply that asks you something.
- Some messages ask a question, such as whether you'd like to update the client yourself or book a time with Auri support. Just answer: Auri records your choice, with your words, so support can get in touch if you asked them to. Something else, or "not now", records nothing, and the message may come back later (at most 3 times).
- A message that has expired (a maintenance window that's over) is never passed on.
- In guest mode, only messages meant for guests too are passed on, and never ones that ask a question.
- A device command that carries a message gets a spoken reply instead of the quick "OK".
- Messages aren't saved in your household's memory.

## The Home dashboard

Hey Auri Client includes the Home dashboard that Auri sets up on its hubs. It builds itself from your areas and floors: a sidebar with the timers, the alarms, a clock, the weather, the calendar and the shopping list, a tile for each area, and a page for each area. It loads with the client and updates with it, so there's nothing to copy or add as a resource.

Hey Auri Client adds it to the sidebar by itself, as **Home** (`/auri-home`), with a **Sticky Notes** dashboard (`/sticky-notes`) that shows every sticky note. They're read only: they build themselves each time, so there's nothing to edit. To open Home first, set it as the default: **Settings → Dashboards**, the ⋮ next to Home, **Set as default**.

A hub where these two were made by hand (before 0.2.24) has them replaced by the client's at the same addresses, so bookmarks and the default still work; settings in the old one's configuration (another weather, calendar or shopping list entity) are kept. A dashboard of your own at either address is left alone, and the client's isn't added.

It uses three custom cards, **Auri Sticky Note Card**, **auto-entities** and **timer-bar-card**, and the client includes all three, so there's nothing else to install (auto-entities and timer-bar-card are their projects' own releases; their licences are in `custom_components/hey_auri_client/www/THIRD_PARTY_LICENSES.md`). The source is in `dashboard/` in this repository; see its README to change and rebuild it, and for hubs that still have the cards as dashboard resources.

The calendar, the shopping list and the alarms on the dashboard follow the mode (see [Calendars and the shopping list](#calendars-and-the-shopping-list)): the guests' while Auri is in guest mode, the household's otherwise. The Home issues card (see [Home issues, and problems guests report](#home-issues-and-problems-guests-report)) shows only while Auri isn't in guest mode, and only to administrators.

## Calendars and the shopping list

Auri keeps two Home Assistant **Local Calendars**, and sets them up itself:
- **Home Calendar**, the household's. It's set up when Hey Auri Client starts.
- **Guest Calendar**, for guests. It's set up once the home hosts guests: your account is set to guest mode or Automatic, or a stay is entered.

Both show on Home Assistant's Calendar page. For now Auri uses only these two; Google and other calendars may come later.

**Which calendar Auri uses follows the mode** (see [Owner and guest mode](#owner-and-guest-mode)):
- **In owner mode,** the Home Calendar. You can also ask for the guest calendar by name ("put the cleaner on the guest calendar").
- **In guest mode,** the Guest Calendar only: guests never see or change the household's.
- **With Automatic,** the same rule as the mode: the Home Calendar only when no stay is under way and someone from the household is home.

The **Auri Mode** sensor (`sensor.auri_mode`) shows the mode between turns: `owner` or `guest`, with your account's setting and both calendars as attributes. The dashboard's calendar switches with it. A mode setting changed on hey-auri.com reaches your hub within 5 minutes, or at once when someone talks to Auri. With Automatic, the switch follows check-in, check-out and who's home within a minute.

**What Auri can do with events:**
- read them;
- add them, once or repeating ("piano lessons every Thursday at 4");
- move or change them;
- remove them. Auri tells you which event, and asks first.

For an event that repeats, Auri asks whether you mean only that one, that one and the ones after it, or all of them. All-day events work too.

**The Guest Calendar is emptied after each stay,** so every guest starts with a clean calendar: when the stay's guest memory is erased (an hour after check-out), or when a new booking replaces a stay before then. Everything on it goes, including what the household added for those guests. What the household puts there before a booking arrives stays until that stay ends. But what Auri adds in guest mode between stays, before the next guests' check-in day (for a cleaner, say, or for you while Automatic mode thinks nobody's home), is removed at their check-in, and Auri says so when it adds it. Keep the house's own events, such as cleaning days, on the Home Calendar.

**The shopping list follows the same rule.** The household keeps Home Assistant's own Shopping list (`todo.shopping_list`). Guests get a **Guest Shopping List**, a Local To-do that Auri sets up together with the Guest Calendar:
- **In guest mode,** Auri reads and changes only the guests' list.
- **In owner mode,** the household's list, or the guests' when you name it ("put towels on the guests' shopping list"), or Home issues ("what did the guests report?").
- **It's emptied with the Guest Calendar,** an hour after check-out. What Auri adds to it in guest mode before the next guests' check-in day goes at their check-in, as for the calendar.

The Home dashboard's shopping list switches with the mode, as the calendar does. The Auri Mode sensor's attributes include both lists, and the Home issues page's address (`issues_panel`).

## Timers, alarms and sticky notes

**Timers.** Ask Auri for a timer ("set a pasta timer for 10 minutes"), and it rings on the device you asked:

- **A voice satellite** rings by itself and counts down on its light ring. Say "stop" or press its button to stop the ringing.
- **The Home Assistant app on a phone** gets a notification on that phone when the timer ends (the app must be allowed to send notifications).
- **Anywhere else** (the web page, an automation, or a satellite whose firmware has no timers), your phones get the notification, or everyone's when you have none on your login. Auri support's account never gets them.

These are Home Assistant's own timers, so the satellite rings with no automation. You can also ask Auri how long is left, to cancel a timer (or all of them), to add or take off time, and to pause or resume one. Name them ("the pasta timer") to tell several apart.

Each timer is a sensor, `sensor.auri_timer_<id>`, which the Home dashboard shows as a timer bar. Its state is `active` or `paused`, with `duration`, `remaining` (the seconds left when the state last changed, as the timer bar reads it), `finishes_at` and the `device` it rings on. Timers set through Home Assistant's own agent show up too.

Timers survive restarts, including the nightly update's. Once Home Assistant is back and the timer's device has reconnected, each one carries on with the time it had left, and one that ran out meanwhile rings at once. A timer whose device doesn't come back within 15 minutes is dropped.

**Before 0.2.8,** the client fired `hey_auri_client.auri_timer_finished` and left the ringing to an automation (the master hub's "DO NOT DELETE" one). That event is gone, so the automation does nothing now: a Repairs notice offers to delete it. To do something else when a timer ends, such as flashing a light, use `hey_auri_client.timer_finished` (see [Events](#events)).

**Alarms.** Ask Auri to wake you ("wake me up at 7", "set an alarm for 6:30 on weekdays", "set a gym alarm for 5:45 on Monday, Wednesday and Friday"), and the alarm rings on the voice satellite you asked, with the same ring as a timer. Say "stop", say the wake word or press the button to stop it; otherwise it stops by itself after 15 minutes. Say "snooze" (or "snooze for 5 minutes") within half an hour and it rings again in 9 minutes (or the time you said); "I'm up" cancels a snooze. With the Auri satellite firmware, the wake word during the ring stops it and keeps listening, so "Hey Auri, snooze" works in one go.

- **Another room:** "set an alarm in Mia's room for 7" rings every satellite in that area (by its name or one of its aliases).
- **From the phone app or the web page,** Auri asks which room's satellite should ring, unless the home has only one. Alarms ring on satellites only, not on phones.
- **Repeating alarms** ring on the days you choose. "Skip tomorrow's alarm" skips one day, and "turn off the gym alarm" keeps it without ringing until you turn it back on. A one-time alarm is removed after it rings.
- You can also ask what alarms you have, change an alarm's time or days, and cancel one or all of them.

Home Assistant has no alarm clock, so Hey Auri Client keeps the alarms and rings the satellites itself: no automation is needed. At the alarm time it starts a 1-second Home Assistant timer on each satellite, which then plays its own timer ring. Each alarm is a switch, `switch.auri_alarm_<id>`, on while the alarm is set, which the Home dashboard lists with its time, days and room. Its attributes include `time`, `repeats`, `next_ring` and `rings_in`. These switches aren't exposed to voice assistants, so "turn off all the switches" can't silence an alarm.

Alarms use Home Assistant's time zone and survive restarts. An alarm that falls while Home Assistant restarts, or while its satellite is offline, rings as soon as the satellite is back, up to 15 minutes late. The nightly update doesn't restart Home Assistant within 15 minutes before an alarm. On the night the clocks go forward, an alarm at a time that's skipped (2:30) rings an hour later; when they go back, an alarm at a time that happens twice rings once.

The ring plays at the satellite's volume: a satellite turned down to 0, or whose media player is muted, rings silently. Its microphone Mute switch doesn't silence the ring, but voice can't stop it then (the button still can).

**Guests** can set alarms too. They see only the alarms set during their stay, and those are removed at check-out. An alarm set in guest mode between stays, before the next guests' check-in day (by a cleaner, say, or by you while Automatic mode thinks nobody's home), is removed at their check-in, so it never rings for them; Auri says so when it's set. One set on the check-in day itself counts as the arriving guests', who may be early. The household's own alarms don't ring while Auri is in guest mode, so guests aren't woken by them: a repeating alarm rings again on its next day in owner mode, and a one-time alarm whose time passes during the stay is removed. Its switch's `paused` attribute is `true` meanwhile. The Home dashboard shows guests only their alarms, and the household only theirs.

To do something when an alarm goes off, such as turning on the bedroom lights, use the `hey_auri_client.alarm_ringing` event (see [Events](#events)).

**Sticky notes.** Each note is a sensor (`sensor.auri_sticky_note_<id>`) whose content is Markdown, so you can show it in a Markdown card, or in the **Auri Sticky Note Card** (`type: custom:auri-sticky-note-card`, with the note's `entity`), which the client includes and which can delete the note. The card shows each note as a piece of coloured paper in handwriting (its colour and slight tilt stay the same), with the note's age at the bottom; as a note ages its paper fades, a little after a week and more each month, until it looks yellowed and old at a year, and no older; the handwriting font comes with the client, and Chinese notes use the system's Kai font; the Sticky Notes view puts the newest first. Notes are kept across restarts. A note can show a picture Auri kept: each picture's link carries a key of its own, so any Markdown card shows it, and it keeps working after a restart.

## Pictures

- **Real photos** come from Wikipedia and Wikimedia Commons. Hey Auri looks them up and downloads them, so the home's address never reaches Wikimedia. Their licences (CC BY, CC BY-SA, public domain) allow keeping a copy with its credit, which is shown under each one.
- **Drawings**, for something made up or personal, come from Gemini's image model: at most 5 a home a day (the home's own day). One Auri won't draw, or that fails, doesn't count.
- **Where it shows**: under the reply in Home Assistant's web Assist dialog (a browser, or the app's built-in web view). Satellites and the phone apps' own Assist screens show plain text, so there it goes on a sticky note, and Auri says so (opened from the Hey Auri chat's mic, it goes in the chat). Hey Auri's voice doesn't read pictures out; a home where a pipeline pairs Auri with another voice gets them on notes instead.
- **Kept**: every photo and drawing is saved in `/config/hey_auri_client/pictures`, which is in every backup (the off-site one too), and listed in the Media panel under **Hey Auri pictures**. A picture is kept for 30 days, and for as long as a sticky note shows it: to keep one, keep it on a sticky note (ask Auri to put it on one), or download it from the Media panel. Once its note is deleted, a picture over 30 days old goes within a day.
- **Guests**: a guest's pictures go in a Guests folder and are deleted, with their sticky notes, when the stay ends, as the Guest Calendar is emptied. A household member signed in to Home Assistant keeps theirs, even in guest mode.
- **Videos**: "show me a video of sperm whales" finds one on YouTube (safe search on) and shows its thumbnail; it shows in the chat or on a sticky note like a picture. Tapping the video plays it right there, in the chat or on the note, and the YouTube link under it opens YouTube. In the Hey Auri chat page, the video comes as YouTube's player, so one tap plays it; in Home Assistant's own chat and on a note, the first tap puts the player in, and on a phone YouTube waits for a second tap. If a Home Assistant update ever changes how its chat works, tapping a video in the chat opens YouTube instead. Nothing is kept (YouTube's videos can't be saved). Each home can search 10 videos a day. Not in mainland China, where YouTube is blocked (Home Assistant's country).
- **Cameras**: "show me the front door" shows a camera exposed to Auri in the web Assist dialog, through a link valid 10 minutes, in owner mode only. It isn't kept, and the picture never leaves the hub.

## The Hey Auri chat

The **Hey Auri** page in Home Assistant's sidebar is a chat with Auri for everyone signed in, administrators or not. The same chat is a card for dashboards (`type: custom:auri-chat-card`, with an optional `height`, 480px by default, and `title`).

- **Where it works**: in a browser, and in the Home Assistant apps on Android and iPhone (open the sidebar, then **Hey Auri**). The apps' Assist button opens the app's own Assist screen, which shows text only and can't take photos, so photos go through this page.
- **Photos**: attach up to 3 a message with the paperclip (on a phone: the camera or the gallery), or paste or drop them onto the chat. Your browser shrinks each to 2,048 pixels and leaves out its hidden details (EXIF), so where the photo was taken never leaves your phone or computer.
- **What Auri does with them**: Auri sees the photos with your message, so it can answer about them ("what plant is this?", "what does this error mean?"), act on them ("add the ingredients on this recipe to the shopping list") or put them on a sticky note ("put this on a sticky note"). Follow-up questions in the next 5 minutes still see them. A photo counts toward your home's daily use of Auri like the words of a message (about as much as a short paragraph).
- **Kept on your hub**: each photo is kept with Auri's pictures (see [Pictures](#pictures)): in `/config/hey_auri_client/pictures`, in the Media panel under **Hey Auri pictures**, for 30 days, and for as long as a sticky note shows it. Hey Auri's cloud passes photos to the AI model to answer and keeps none of them.
- **Replies** show Auri's pictures and videos, as in Home Assistant's web Assist dialog. A video is YouTube's player, played with one tap, and keeps playing while you ask the next question.
- **Stickers**: now and then Auri puts a sticker above a reply: hello, happy, laughing, love, hug, party, proud, cool, thumbs up, salute, thinking, surprised, oops, sad, sleepy or wink. When you chat or joke around, up to every other reply has one; plain answers have none. After a quick command, about one "OK" in three comes with the salute. Stickers show in Home Assistant's web Assist dialog too. They're never spoken.
- **Voice**: tap the mic and talk. Listening stops when you stop talking (or tap again), and your words go out with any photos you attached, so you can ask about a photo out loud. The words are written down by the speech-to-text of the voice assistant that uses Hey Auri (Settings > Voice assistants), and Auri's reply is spoken in that assistant's voice. When Auri asks you something back, the mic opens again; if what it hears then isn't said to Auri, Auri stays silent. Anything you type, or say after tapping the mic, is always answered. The speaker button at the top mutes spoken replies (remembered in that browser); typed messages are never spoken.
- **Voice at home, in the phone apps**: a page gets the microphone only over https, and at home Home Assistant is usually at an `http://` address such as `http://homeassistant.local:8123`. There, the mic opens the app's own Assist screen, already listening. Say all you want and close it: your words and Auri's replies are in the chat, in the same conversation, so Auri knows what you typed before and sees the photos you attached. Pictures, videos and stickers wait in the chat: that screen shows only words. At your remote (https) address, the page listens itself.
- **Voice in a computer's browser** works only at an https address, such as your remote address. At an `http://` one, the mic says so.
- The chat stays on screen while you move around Home Assistant in the same browser tab. **New chat** starts over.

## Automatic updates (homes Auri set up)

On a home Auri set up, Hey Auri Client keeps itself on the version Auri support approved:

- Once a night, at a random minute between 03:00 and 03:30 (the first half of the hour before memory's night job, which moves with **A day ends at**), it asks Hey Auri which version to run.
- If that version isn't installed, it first backs Home Assistant up with your automatic backup settings (**Settings → System → Backups**) and waits for it to finish: an update can change data an older version can't read, so this backup is the way back. Without a finished backup (it failed, or took over 45 minutes), nothing is installed that night.
- Then it installs that version through Home Assistant's Marketplace (its Hey Auri Client update), and restarts Home Assistant, which new code needs. Nothing is backed up or restarted on a night with nothing to install.
- It waits for another night while a voice satellite is in a conversation or an alarm rings within 15 minutes, and stops trying a version after 3 failed nights (a backup that didn't finish counts as one). Auri support sees that.
- Auri approves a version for a few homes first, then for everyone. An older approved version rolls back.

Every other account, including one that set up Home Assistant itself, gets no version from Hey Auri, so nothing happens: update from the Marketplace as usual. A Hey Auri Client copied into `custom_components` by hand can't update itself this way.

**Voice satellites** that Auri set up update the same night, before Hey Auri Client itself:

- Their firmware downloads its own updates from Hey Auri and installs only firmware Hey Auri signed. Each has an **Auri firmware** update in Home Assistant.
- Hey Auri Client puts the approved firmware on them one at a time: it asks the satellite to check for the version, installs it, and waits until the satellite is back on it (it restarts by itself, in about a minute; Home Assistant doesn't restart).
- A satellite in a conversation or ringing, or any satellite while an alarm rings within 15 minutes, is left for another night. A satellite that's offline (unplugged, or off the Wi-Fi) is tried again every night until it's back, and Auri support sees one that's been offline for a week. A satellite that's online stops being tried after 3 failed nights for a version (the version wasn't there for it, or it didn't come back on it). Auri support sees that, and sees satellites whose firmware can only be updated by USB.
- Only satellites Auri set up count: those with an **Auri firmware** update, and those Auri support flashed (named `auri-voice-<id>` in ESPHome) whose firmware still updates only by USB. Other ESPHome satellites, such as your own ESP32-S3 Box build, are left alone.

## Off-site backups (the Hey Auri location)

With **Cloud copy** on, Hey Auri Client adds **Hey Auri** to the backup locations under **Settings → System → Backups**. A backup kept only on the hub is lost with the hub; one in the Hey Auri location can be restored on a new hub.

- **Your choice**: **Also keep a copy in Hey Auri's cloud (Canada)** under **Hub security** on your dashboard at hey-auri.com. New accounts start with it off: your backups stay on the hub. Hey Auri tells the hub with each answer, and the hub checks every 5 minutes, so a change reaches it within minutes.
  - **Off**: Hey Auri leaves your automatic backup locations and isn't offered. If it was the only one, the hub's own disk takes its place, so the backups go on at home. Copies already in Hey Auri's cloud stay there: turn Cloud copy back on to see or delete them.
  - **On**: Hey Auri is offered and added to your automatic backup locations, also after you turn it off and on again.
  - **In Home Assistant**: the first screen of Hey Auri Client's settings (**Settings → Devices & services → Hey Auri Client → Configure**) shows whether Cloud copy is on, with a link to the dashboard. It's changed only on the dashboard, by the account owner.
- **What's stored**: the backup exactly as Home Assistant made it, encrypted with your backup encryption key. Hey Auri keeps encrypted backups only: with encryption off for the Hey Auri location, the upload is refused.
- **Where**: Hey Auri's storage in Canada, in a folder of your account's own. The hub uploads straight to it in parts of 100 MB, through short-lived links Hey Auri hands out after checking the hub's signature; the backup doesn't pass through Hey Auri's servers, and the hub holds no storage keys. A part that fails is tried again, up to 5 times.
- **How many**: as many as your automatic backup settings keep (7 on hubs Auri set up), and at most 10 per account, for backups of up to 10 GB. A deleted backup can be brought back by Auri support for 15 days.
- **Added once**: with Cloud copy on, the location is added to your automatic backup locations the first time it's offered. If you take it off in Home Assistant, it stays off (until you turn Cloud copy off and on again).
- **Restoring on a new hub**: set up Hey Auri Client with the same account (its client ID and secret are on your dashboard at hey-auri.com), open **Settings → System → Backups**, choose a backup in the Hey Auri location and restore it with your backup encryption key. On hubs Auri set up, Auri support keeps that key.
- Not offered when Home Assistant's country is mainland China: the backups would leave the country.
- On update nights, the backup before an update includes the upload. If it isn't done after 45 minutes, nothing is installed that night, and the backup carries on.

## Services

| Service | What it does |
|---|---|
| `hey_auri_client.start_auri_timer` | Starts a timer. Takes `duration` in seconds, an optional `name`, and where it rings: a `device_id` (a voice satellite, or a phone with the app) or a satellite's `satellite_speaker`. Without one, the caller's phones get a notification when it ends, or everyone's. |
| `hey_auri_client.get_auri_timers` | Returns every timer, running or paused. |
| `hey_auri_client.create_auri_sticky_note` | Creates a note. Takes `markdown`, plus optional `title` and `note_id`. Fails if the `note_id` already exists. |
| `hey_auri_client.delete_auri_sticky_note` | Deletes the note with the given `note_id`. |
| `hey_auri_client.get_auri_sticky_notes` | Returns all notes. |
| `hey_auri_client.assign_mac` | Adds MAC addresses to a media player for Wake-on-LAN, and for pairing it with its Music Assistant player. Use it when a device has more than one network interface and Home Assistant only knows one of them. |
| `hey_auri_client.check_for_update` | Does now what happens every night on homes Auri set up (see [Automatic updates](#automatic-updates-homes-auri-set-up)): asks Hey Auri which version to run, puts the approved firmware on each voice satellite that can update itself, installs the client's version from the Marketplace if it isn't installed, and restarts Home Assistant if it was. Returns what happened (`off`, `current`, `installed`, `busy`, `backup_failed`, `install_failed`, `failed`, `no_entity` or `unreachable`), and under `firmware` what each satellite did (`current`, `installed`, `busy`, `offline`, `failed_tonight`, `failed` or `no_entity`). |
| `hey_auri_client.sync_bookings` | Reads the booking calendar now, rather than waiting for the next 30-minute check, and returns what it found: the number of bookings, the next booking, and whether the Guest options changed. |
| `hey_auri_client.run_memory_job` | Runs the nightly memory processing now, for your memory and then the guests' (when guest memory is on). Without `date`, processes the days that were missed (`days_back`, default 7). With a `date`, processes that day, which must be over; add `force: true` to process a day again. Returns what was learned. Without `date`, it also rates imported preferences not rated yet, in your memory only (`rated_imports`: how many were rated, raised and made private; see [Old saved preferences](#old-saved-preferences)), and in each memory compares what was saved in conversation or imported since the last run (`compared_saves`: how many, what the comparison said about the ones with a close memory, and each one retired, with the memory that already says it). Each day's result also says what speech-to-text misheard: `mishearings` (new pairs), `mishearings_again` and `mishearings_wrong` (pairs dropped after a correction). |

## Events

| Event | Data |
|---|---|
| `hey_auri_client.conversation_finished` | `conversation_id`, `client_id` (the config entry ID), `user_input`, `response` |
| `hey_auri_client.timer_finished` | `timer_id`, `entity_id`, `name`, `duration`, and the `device_id` it rang on (none for a timer that notified phones) |
| `hey_auri_client.alarm_ringing` | `alarm_id`, `entity_id`, `name`, `time` (HH:MM), the `device_ids` of the satellites it rings on, and `snoozed` (whether it's a snoozed ring) |
| `hey_auri_client.memory_run_finished` | `day`, `scope` (`owner` or `guest`), `status` (`succeeded`, `failed` or `skipped`), `reason`, and when it succeeded `digest`, `exchanges`, `facts_added`, `facts_updated` and `facts_confirmed` |

The **Auri Memory** sensor (`sensor.auri_memory`) shows whether memory works: `disabled` (not set up), `starting`, `enabled`, `unavailable` (the database can't be reached; Auri keeps working without memory and catches up later) or `error` (a setup problem; see its `error` attribute). Its attributes also show the last nightly run, guest memory's state (`guest_memory`: `on`, `off`, or `closed` after a stay has ended), and when it was last reset or erased.

## What is sent to the Auri cloud

- **With each request**:
  - your message;
  - the exposed entities' IDs, names, aliases, states, areas and selected attributes;
  - your home's location (latitude and longitude, time zone, country);
  - the current time, the Home Assistant user's name, the language, and which device and area you're speaking from;
  - whether a booking is under way and when its guests check out, whether anyone from your household is home (yes or no, not who), whether Auri should ask the guests their name or whether anything was broken, and your home's language (for problems guests report);
  - whether the reply will be shown on a screen (Home Assistant's web Assist dialog or the Hey Auri chat), where Auri may add a sticker.
- **For voice**: your audio, to transcribe it, with the words speech-to-text should expect (the names and other names of your household's people and pets, your guest's name during a stay, "Auri", and the names and aliases of your rooms and of the devices exposed to Auri), and Auri's reply text, to turn it into speech. When a satellite starts listening after a quiet half-minute, two signed requests with nothing in them get the cloud ready while you speak. As soon as you stop speaking, the words heard so far go to the cloud (again as further words arrive) so it can guess which of Auri's skills the request needs, such as lights or timers, and have it ready: the same words the request sends a moment later. The cloud keeps none of it.
- **Whether the signed-in user is an administrator** (yes or no), so automations are offered only to administrators.
- **Hourly, when something changed, and once a day anyway: your hub's security, as counts and yes or no only**, shown under Hub security on your dashboard at hey-auri.com, and to Auri support to see which hubs need attention:
  - the Home Assistant and Hey Auri Client versions, and how many updates are waiting;
  - whether Home Assistant is reachable from outside the home, whether failed logins lock anyone out, and how many accounts can sign in from outside without two-factor login (the number, not who);
  - whether Auri support's account is chosen, has two-factor login and is signed in now, and when it last signed in;
  - on homes Auri set up, the version Hey Auri Client should run and whether its automatic update worked;
  - your automatic backups: how often, how many are kept, whether the Hey Auri location is one of them, and a fingerprint of the backup encryption key (it can't be turned back into the key; Auri support uses it to check that each hub has its own key, and that they keep the current one).
- **Your backups, in the Hey Auri location**, with Cloud copy on (see [Off-site backups](#off-site-backups-the-hey-auri-location)): each backup, encrypted with your key, and Home Assistant's details of it (its name, date, size, version and which apps and folders it includes).
- **Once a night**, the question of which Hey Auri Client version and satellite firmware to run (a signed request with nothing in it).
- **When you answer a message from Hey Auri** (see [Messages from Hey Auri](#messages-from-hey-auri)): your choice, your words, and the speaker's name if Auri knows it, kept with your account's email so Auri support can contact you.
- **When Auri needs it**: the results of the tools it uses, such as your shopping list, your calendar events or the guest instructions you configured.
- **Photos you attach in the Hey Auri chat**: a smaller copy (at most 1,536 pixels across) with each request of that conversation for 5 minutes, so the AI model can see it. The cloud doesn't keep it, and the link to the photo on your hub never leaves the hub.
- **With memory set up**, in owner mode (and in guest mode with guest memory on, for the guests' memory):
  - with each request: the speaker's name, the names of the household's people and pets (with their other names), and the memory notes and profile Home Assistant picked for that message;
  - the text of memories that need a search key (an embedding), such as preferences imported from an earlier version, so the cloud can compute it;
  - once, the text of preferences imported from an earlier version, so the cloud can rate how important and how private each one is;
  - for a message that isn't in English: its text, also to compute a search key, so Home Assistant can look for memories by meaning. With Auri's speech-to-text, this starts as soon as you stop speaking, on the words heard so far, and again as each further word arrives; the key whose words match the final transcript is used, and the others are dropped;
  - with guest memory on, once after each stay: the stay's conversations and the open items on your Home issues, so the cloud can find problems the guests mentioned (see [Home issues, and problems guests report](#home-issues-and-problems-guests-report)). It returns only the problems and keeps nothing;
  - every night: the day's conversations (with passwords, card numbers and similar removed), the names of the people, pets and subjects Auri knows, and, for each new fact (and each memory saved in conversation or imported), the few stored memories most like it, so the cloud can summarize the day and tell what's new; and each person's or pet's name memory picked up that night, once, with the household's names beside it, so the cloud can tell whether it's one of theirs in another language or a nickname. The cloud returns the summary, the facts and the names that may match, and keeps none of it.

Guest details, timers and notes are stored in Home Assistant, and memories in your own PostgreSQL database. The cloud uses conversation history for about 5 minutes, so that follow-up questions work. After that the history expires and is deleted automatically, usually within a few days. If memory debugging is turned on for your account, the memory notes and profile sent with each message are kept in that history too, and expire with it. See the [Privacy Policy](https://hey-auri.com/privacy.html).

## Remote access

With remote access, through a tunnel such as the Cloudflared add-on, Home Assistant Cloud or another reverse proxy, Home Assistant's login page is on the internet. Two of its defaults matter then, and Auri raises a Repairs notice for each:

- **Failed logins never lock anyone out.** Home Assistant allows unlimited attempts by default. In **Settings** → **System** → **Network**, under **HTTP server**, turn on **Enable IP banning** and set **Login attempts before ban**, for example to 5.
  - Behind a tunnel or another reverse proxy, also turn on **Trust X-Forwarded-For** and add the proxy under **Trusted proxies** (`172.30.33.0/24` for the Cloudflared add-on). Otherwise every remote login seems to come from the proxy, and a ban would lock out everyone.
  - To let a banned address in again, delete its line from `ip_bans.yaml` and restart.
- **An account can sign in with a password alone.** Turn on two-factor login for every account that signs in from outside: the person's profile, **Security**, **Authenticator app**. Phones and browsers already signed in stay signed in; a new one asks for the code once. An account that never needs remote access can be set to **Local access only** under **Settings** → **People**.

Auri only checks when Home Assistant looks reachable from outside: an external URL, Home Assistant Cloud's remote access, or a trusted reverse proxy. It checks when Home Assistant starts and every hour.

### Auri support's account

On a Home Assistant that Auri set up, Auri support has an account of its own to help you remotely, with two-factor login. It's the account whose username is `support`, unless another one (or None) is chosen under **Auri support** in the [options](#options). Then:

- **You're told each time it signs in**: a notification in Home Assistant and on the phones with the Home Assistant app, saying whether it was in a browser or the app, and from which address. A long-lived access token made for it is announced the same way.
- **Each sign-in ends 12 hours after it was made**, in use or not: the browser or app is signed out, and a long-lived access token stops working. Home Assistant would otherwise keep a sign-in for 90 days after its last use.

Auri checks the account's sign-ins every minute. Sign-ins already there when the account is chosen aren't announced, but they end 12 hours after they were made too. To stop Auri support signing in at all, turn off **Active** for its user under **Settings** → **People** → **Users**.

For a holiday rental, also keep the guests' Wi-Fi apart from Home Assistant and the voice satellites (most routers call it a guest network or client isolation): anyone on the same network can reach Home Assistant directly, without going through the tunnel.

## Troubleshooting

| What you see or hear | What to do |
|---|---|
| "There is an issue with your account, please log in to resolve it" | The voice service rejected your credentials, or your subscription isn't active. Log in at [hey-auri.com](https://hey-auri.com) to check your subscription, and make sure the Client ID and Shared secret match your dashboard. |
| "There is a limit reached, please try again in a bit." | You've reached a usage limit. Try again later. |
| "Something went wrong: …" | This usually means wrong credentials or a network problem. Check the Client ID and Shared secret, then check the logs. |
| Auri doesn't know about a device | Expose the entity under **Settings → Voice assistants → Expose**. |
| Auri asks you to set up Music Assistant | Music playback needs [Music Assistant](https://music-assistant.io). |
| Volume or mute only changes while music plays | The log says which Music Assistant players are paired with their speakers ("Music Assistant players and their speakers: …"), or that Hey Auri Client can't read Music Assistant's players, which a Home Assistant or Music Assistant update can cause. Auri support sees the second on their list of hubs to check. A player on a device with two network connections pairs once you add its other MAC with `hey_auri_client.assign_mac`. |
| Auri listens or replies in the wrong language | Ask it to switch (for example, "speak English"), or change **STT default language** in the General options. |
| An automation's sentence trigger didn't run | If Auri had just asked you something, Home Assistant sent your answer straight to Auri. Say the sentence again after the wake word. |
| The satellite stopped listening after a few answers | After 10 answers in a row without the wake word, Auri waits for it again (see [Keeping the mic open](#keeping-the-mic-open)). Say the wake word to carry on. |
| Auri didn't answer something said right after its reply | It was heard without the wake word and didn't sound like it was said to Auri. Say the wake word and ask again. |
| The satellite answered its own reply | It opened its mic before its reply finished playing, a bug in ESPHome before 2026.11. Update the satellite's firmware. Auri doesn't answer speech that is mostly its own last reply. |
| A home in mainland China gets Uber or Google Maps links | Set Home Assistant's country to China (**Settings → System → General**, or **Home information** in newer versions; moving the home's location doesn't change it), or choose **Amap (China)** under **Rides and maps** on your Hey Auri dashboard (see [Homes in mainland China](#homes-in-mainland-china)). |
| The QR code opens the Auri home page | Home Assistant couldn't get the session page from the Auri cloud (see the logs). Press **Refresh Session**. |
| Auri says memory isn't set up | Set it up under **Configure → Memory** (see [Memory](#memory)). In guest mode, memory is off unless **Let guests use memory** is on in the Guest options (see [Guest memory](#guest-memory)). |
| Saving the Memory options fails | The message says what to fix. Most often pgvector isn't enabled in the database: run `CREATE EXTENSION vector;` in it as an administrator. |
| **Settings → Repairs** says some logins look like services, not people | Open the notice and check who uses each login. Auri counts each login's person as a household member, so a login that a service or a device uses should be **Not a person**. |
| **Settings → Repairs** says Auri may know one pet or person under two names | Open the notice. For each pair, choose the same one (and which name to keep) or two. A name in another language or a nickname, said to be a Home Assistant person's, is added to their aliases. See [One name, two spellings](#who-is-speaking). |
| Automatic stays in guest mode while you're home | Check **Settings → People**: your phone may be tracked on another person, such as Admin, whose login is **Not a person**. Answer the Repairs notice "Auri ignores a phone when deciding who's home", or add the phone to your own person. |
| Auri counts a service, like MQTT-user, as a household member | Set its login to **Not a person** under **Configure → Who uses each login**. |
| `sensor.auri_memory` is `unavailable` | Home Assistant can't reach the database. Auri keeps working without memory, holds on to the latest conversation (up to 1,000 messages), and saves it when the database is back. |
| `sensor.auri_memory` is `error` | Its `error` attribute names the problem, for example `pgvector_missing`, `insufficient_privilege` or `schema_too_new` (the database was set up by a newer version of this integration: update it). |
| Auri uses the wrong name for the guests | A name typed in **Guest name** is always used. Otherwise it's the one the guests gave Auri, shown at the top of the Guest options: type the right one in **Guest name**. |
| A booking didn't fill in from the calendar | Look at the `error` and `last_sync` attributes of `sensor.auri_guest_stay`, or run `hey_auri_client.sync_bookings`. If you reset the link on Airbnb, paste the new one under **Configure → Booking calendar**. |
| Auri didn't learn something from yesterday | Check the `last_nightly_run` attribute of `sensor.auri_memory`, or run `hey_auri_client.run_memory_job` and look at what it returns. |

To turn on detailed logs, add this to `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.hey_auri_client: debug
```

To see where a voice reply's time goes, log only `custom_components.hey_auri_client.timeline` at `debug`. Each reply then logs one line, `Auri turn timeline: …`, in milliseconds: from the end of your speech to the transcript, to Auri's agent, the memory lookup, the requests to the Auri cloud, the speech request, and the reply's first audio reaching Home Assistant. The satellite's own part (buffering and playback) isn't in it. Home Assistant's pipeline debug view times the stages from its side: **Settings → Voice assistants**, the assistant's **⋮** menu, **Debug**.

## Support

- Website: [hey-auri.com](https://hey-auri.com)
- Issues: [github.com/williamshen26/AuriClient/issues](https://github.com/williamshen26/AuriClient/issues)

## License

Hey Auri Client is licensed under the [Apache License 2.0](LICENSE). The license covers this integration's code only: it doesn't grant use of the Hey Auri name or logo, and the integration needs an Auri account to work.
