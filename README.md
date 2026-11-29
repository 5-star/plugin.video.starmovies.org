plugin.video.starmovies.org
===========================
Your [www.starmovies.org](https://www.starmovies.org) lists inside Kodi.

Requires **Kodi 20 (Nexus) or newer**.

Setup
-----
1. Kodi: *Add-ons → Star Movies → Settings → Account → Connect with a code*.
2. Open [www.starmovies.org/link](https://www.starmovies.org/link) on your phone or computer (signed in) and enter the code shown in Kodi.

Prefer to type it? Create an **API key** in your account (it starts with `sm_`), paste it in *API key* and press **Test connection**.

Upgrading from 7.x: the user/password login was replaced by the API key, enter the key once.

Features
--------
- **Your lists** – every list of your account, with the number of items and whether it is public.
- **Browse** – posters, year, director, watched status, 50 items per page ("Next page (2 of 50)").
  - Titles **in your Kodi library** play directly (movies) or open the show (TV shows).
  - Other titles open in **TMDb Helper** (when installed) to see details and play them with your players.
  - **People** in a list show their movies and TV shows in your library.
- **Rate** (1–10 or remove) and **mark watched / unwatched** from the lists (context menu) and from the
  Kodi library (context menu *StarMovies* on movies, TV shows and episodes with an imdb id).
- **Register what you watch** – movies and episodes watched to at least 80% are marked as watched,
  from the library or from any addon that provides the imdb id.
- **Synchronise** – send watched titles and ratings from the Kodi library to the site, or receive them from the site into the library.

Settings
--------
**Account** – *API key*, *Test connection*.

**Update StarMovies** – movies, TV shows, notification (what you watch or mark as watched in Kodi updates the site).


Synchronise
-----------
Settings, categories *Send to StarMovies* and *Receive from StarMovies*. Each button asks first, and the *Show the list...*
buttons show the titles that would change without changing anything.
- Kodi library to StarMovies: watched titles, ratings.
- StarMovies to Kodi library: watched titles (with their date), ratings (differing ratings are replaced; nothing is marked as unwatched).
The lists read from the site (50 per page) are kept for 10 minutes, so comparing and then sending or receiving reads them once.

API
---
The addon uses the StarMovies Kodi API with `Authorization: Bearer <key>`:
`GET /api/kodi/me`, `GET /api/kodi/lists`, `GET /api/kodi/lists/{id}?pageNum=N`,
`POST /api/kodi/rating {imdbId, rating}`, `POST /api/kodi/watched {imdbId, watched, date?}`.

Installation
------------
1. Download [5star.zip](https://www.starmovies.org/5star.zip) (the 5 Star repository)
2. Kodi: *Settings → Add-ons → Install from zip file* and pick the downloaded file
   (enable *Unknown sources* first if Kodi asks)
3. *Install from repository → 5Star Kodi addons → Star Movies*

> **Kodi 20, 21 or 22 and no new version appears?** Repository 6.4.0 and older is no longer accepted by
> these Kodi versions, so nothing updates. Install `5star.zip` again once, over the old one (settings are kept).
> [Step by step (EN/PT)](https://github.com/5-star/repository.5star#no-new-versions-appear--não-aparecem-versões-novas)
>
> **Kodi 20, 21 ou 22 e não aparece a versão nova?** O repositório 6.4.0 ou anterior já não é aceite por
> estas versões do Kodi, por isso nada atualiza. Instale o `5star.zip` outra vez, por cima do antigo (as definições mantêm-se).
> [Passo a passo (EN/PT)](https://github.com/5-star/repository.5star#no-new-versions-appear--não-aparecem-versões-novas)

Release history
---------------
7.1.0 - New StarMovies API: connect with a code (www.starmovies.org/link) or API key, menu from the site (Watched,
        Rated, Following, your lists) with pages, library playback, TMDb Helper for the rest, rate / watched from
        lists and library, automatic updates of what you watch, two-way synchronise with a preview.
        Collection sync and watchlist/favourites marking removed (not in the new API)<br />
7.0.0 - Rewritten for Kodi 20+: watched registration (moved from Last Played), working background
        sync, context menu fixed, new settings, Portuguese translations<br />
6.2.0 - Set user agent<br />
6.0.0 - Kodi 19<br />
1.0.1 - Initial release
