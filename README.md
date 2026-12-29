plugin.video.starmovies.org
===========================
Your [www.starmovies.org](https://www.starmovies.org) lists inside Kodi.

Requires **Kodi 20 (Nexus) or newer**.

Setup
-----
1. Kodi: *Add-ons → Star Movies → Settings → Account → Connect with a code*.
2. Open [www.starmovies.org/link](https://www.starmovies.org/link) on your phone or computer (signed in) and enter the code shown in Kodi.

Prefer to type it? Create an **API key** in your account (it starts with `sm_`), paste it in *API key* and press **Test connection**.

Upgrading from 6.x: the user/password login was replaced by the API key (or the code), connect once.

Features
--------
- **Main menu from the site** – *Activity* (Watched, Rated, People I follow), *Library* (Movies, Shows) and *My lists*,
  with the number of items.
- **Whole lists, sorted by Kodi** – each list opens complete (kept for 30 minutes) with posters, year, runtime, watched
  status and, depending on the list, rating, release date or the date you watched it. Kodi's *Sort by* works on all of it.
  - Titles **in your Kodi library** play directly (movies) or open the show (TV shows).
  - Other titles open in **TMDb Helper** (when installed) to see details and play them with your players.
- **People you follow** – every title of the person (directors and actors) with their role, whether you watched it,
  your rating and the lists it belongs to; *What's new* shows the new titles of the people you follow.
- **Rate** (your current rating is preselected), **mark watched / unwatched** and **add to / remove from your lists**
  (a list of all your lists, those the title belongs to ticked) from every title, in the lists and in the Kodi library
  (context menu *StarMovies*).
- **StarMovies: Info** (context menu on movies, TV shows, seasons and episodes) – the title page: backdrop,
  poster, plot, IMDb rating, director, cast, crew, trailers and videos (played with the YouTube add-on), fanart and
  posters; choosing a person opens theirs: photos, biography and filmography, the titles in the Kodi library
  highlighted. Pictures open in a lightbox; the windows use the fonts of the current skin.
- **Keeps StarMovies up to date** – movies and TV shows watched to at least 80%, or marked watched / unwatched in
  the Kodi library, update the site (library or any addon that provides the imdb id).
- **Your library on StarMovies** (settings, off until you turn it on) – sends the movies and episodes of the Kodi
  library: path of the file (never the user / password of a network share), size, video and audio details and subtitles
  with their language. What Kodi does not know is read from the header of each .mkv / .mp4, once. Only you see the files.
  Only what StarMovies does not have, or has different, is sent: Kodi is compared with the site. An account has one library: Kodis that
  share a central database (MySQL, in `advancedsettings.xml`) have the same one, and any of them may send it; a Kodi with
  another library is refused, unless you choose to put it in the place of the one there. A TV show that IMDb does not have goes as
  movies when its episodes are movies there; the id of each one is also saved in the Kodi library. The other titles without an IMDb id are
  solved in myKodi (Differences between Kodi and StarMovies).
  After sending everything by hand, it says how many titles are without id, or in the site but not in Kodi: they are solved in myKodi.
- **StarMovies: Subtitles** (context menu on movies and episodes) – say whether each subtitle is in sync, out of sync
  or unknown; the site shows it.
- **Synchronise both ways** – settings, with the list of what would change before anything is done.

Settings
--------
**Account** – *Connect with a code*, *API key*, *Test connection*.

**Update StarMovies** – movies, TV shows, notification.

**Send to StarMovies / Receive from StarMovies** – watched titles and ratings, Kodi library to site and back, each with
a button that shows the list of titles that would change without changing anything. Receiving adds watched status with
its date and replaces differing ratings; nothing is marked as unwatched.

API
---
The addon uses the StarMovies Kodi API with `Authorization: Bearer <key>` (`pageSize` up to 500):
`GET /api/kodi/library`, `/library/movies`, `/library/shows`, `/me`, `/lists/{id}`, `/watched`, `/rated`, `/following`, `/people/{nm}/titles`,
`/titles/{imdb}`, `/titles/{imdb}/lists`, `/people/{nm}`; `POST /rating`, `POST /watched`, `PUT` and `DELETE /lists/{id}/items/{imdb}` and `/library/titles/{imdb}`;
`POST /library/state`, `/library/items`, `/library/changes` and
`/library/subtitle` for the files, `GET /similar` for the episodes of TV shows without id;
`POST /pair/start` and `GET /pair/{device}` to connect with a code.

Installation
------------
1. Download [5star.zip](https://www.starmovies.org/5star.zip) (the 5 Star repository)
2. Kodi: *Settings → Add-ons → Install from zip file* and pick the downloaded file
   (enable *Unknown sources* first if Kodi asks)
3. *Install from repository → 5Star Kodi addons → Star Movies*

> **Do not install from GitHub's "Code → Download ZIP" or "Source code (zip)".** GitHub generates those files
> and the folder inside is named like `plugin.video.starmovies.org-master` instead of `plugin.video.starmovies.org`, so Kodi cannot install it. Use `5star.zip`
> above, or the zip in the [Releases](https://github.com/5-star/plugin.video.starmovies.org/releases/latest).

> **Não instale a partir de "Code → Download ZIP" nem de "Source code (zip)" do GitHub.** Esses ficheiros são gerados
> pelo GitHub e a pasta lá dentro chama-se, por exemplo, `plugin.video.starmovies.org-master` em vez de `plugin.video.starmovies.org`, por isso o Kodi não
> consegue instalar. Use o `5star.zip` acima, ou o zip em [Releases](https://github.com/5-star/plugin.video.starmovies.org/releases/latest).

> **Kodi 20, 21 or 22 and no new version appears?** Repository 6.4.0 and older is no longer accepted by
> these Kodi versions, so nothing updates. Install `5star.zip` again once, over the old one (settings are kept).
> [Step by step (EN/PT)](https://github.com/5-star/repository.5star#no-new-versions-appear--não-aparecem-versões-novas)
>
> **Kodi 20, 21 ou 22 e não aparece a versão nova?** O repositório 6.4.0 ou anterior já não é aceite por
> estas versões do Kodi, por isso nada atualiza. Instale o `5star.zip` outra vez, por cima do antigo (as definições mantêm-se).
> [Passo a passo (EN/PT)](https://github.com/5-star/repository.5star#no-new-versions-appear--não-aparecem-versões-novas)

Release history
---------------
7.3.2 - TV shows whose episodes are movies on StarMovies are sent as those movies; the differences are solved in myKodi<br />
7.3.1 - Follows the new library of StarMovies, no longer kept as lists<br />
7.3.0 - Send the Kodi library to StarMovies (files, video, audio, subtitles); say whether each subtitle is in sync<br />
7.0.2 - Pages open faster (the Kodi library is read once into a local database, rebuilt only when it changes); lists are shown as videos, so Kodi's "unwatched only" filter is not shared with the library<br />
7.0.1 - Lists load 50 titles at a time again (Next page), with the standard sorting (the site's order, title and year)<br />
7.0.0 - Rewritten for Kodi 20+ with the new StarMovies API: connect with a code (www.starmovies.org/link) or API key,
        menu from the site (Watched, Rated, Following, your lists) with pages, library playback, TMDb Helper for the
        rest, rate / watched from lists and library, automatic updates of what you watch, two-way synchronise with
        a preview. Collection sync and watchlist/favourites marking removed (not in the new API)<br />
6.2.0 - Set user agent<br />
6.0.0 - Kodi 19<br />
1.0.1 - Initial release
