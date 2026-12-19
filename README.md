# MediaVPN

## 0.2.57 · Stabil forbindelse til MediaSeed

Når Docker fortsat melder Gluetun sund, men den seneste måling er fejlet én gang, kan MediaVPN kontrollere forbindelsen direkte igen. Det kræver en vellykket måling fra samme opstart inden for 90 sekunder og en enkelt fejl under 10 sekunder gammel. Den direkte kontrol har tre sekunders tidsgrænse. En ny fejl, manglende svar eller en genstart blokerer klienten. Alle kontroller af tunnel, offentlig IPv4, netværk, port og klient gælder stadig.

En godkendt kontrol kan bevare klienten og den eksisterende port. Hvis en ny separat port er nødvendig, venter MediaVPN fortsat 75 sekunder på udløb af den gamle tildeling. Efter start af porthjælperen eller torrentklienten venter overvågningen ét sekund før næste gennemgang. Normalt venter den fem. Diagnostikken skelner mellem gamle målinger, fejl ved den direkte kontrol og ændringer under kontrollen.

## 0.2.56 · Mere plads på mobilen

Forbindelse og Cloudflare deler en enkelt fast bjælke med logo, link til MediaHub, indstillinger og konto. På de mindste skærme vises fanerne med ikoner. Menuvalget på din computer bevares, når du bruger telefonen.

## 0.2.55 · Stabile knapper

Knapperne skifter farve, når du peger på dem. De bliver på plads, også når du rammer helt ude på kanten.

## 0.2.54 · Navigation og forbindelser

Logoet står til venstre i topbjælken, og linket til MediaHub er samlet med de øvrige handlinger. På telefonen deler profilens navn og status en linje, når der er plads.

## 0.2.53 · Fortsæt delvist hentede dele

Den lokale kilde kan tilbyde både manglende og påbegyndte dele til MediaSeed.
Kilden skal stadig kunne bevise hele delen. Klienten vælger selv de manglende
blokke. Ved den afsluttende kontrol tælles hver sendt byte højst én gang pr.
runde og kun i de dele, som klienten har godkendt.

## 0.2.52 · Måling og verificerede dele til MediaSeed

MediaSeed kan måle op til seks offentlige søgeresultater ad gangen.
Gruppen kræver en gyldig maskinsession og skal bestå af forskellige, gyldige
torrent-id'er. Målingen bruger en kortlivet klient i det verificerede
VPN-netværk uden adgang til mediefiler. Hjælpen til en fastlåst download
kan hente offentlige metadata og tilbyde den samme offentlige torrent
nyligt observerede peers. Brugeren kan ikke angive vilkårlige netadresser.

En ekstra kilde kræver to forskellige v1-torrents, samme størrelse,
samme delstørrelse og samme kontrolsummer i samme rækkefølge. Begge skal
have samme identitet og tilføjelsestid som ved valget. MediaVPN læser kun
allerede bekræftede dele fra godkendte mapper og kontrollerer hver del igen.
En kort lokal forbindelse til klientens eget VPN-interface tilbyder højst
128 MiB ad gangen. qBittorrent kontrollerer og gemmer delene. Der åbnes
ingen nye lytteporte. Manglende VPN-verifikation spærrer handlingen.

Funktionen bruger den eksisterende qBittorrent-klient og libtorrent.
Der er ingen nye rettigheder, drev eller porte at konfigurere ved installation
eller opgradering. Forbindelsen kræver TCP på tun0 i den administrerede klient.

## 0.2.51 · Mere plads i profil- og domænevisningen

Profilhandlinger, kontomenu og de to afsnit med tekniske oplysninger og apps
har nu plads til en synlig fokusramme på både telefon og pc.

## 0.2.50 · Ny portkontrol efter afvist forbindelse

Hvis porttjenesten afviser forbindelsen under en fornyelse, lukker porthjælperen straks adgangen for både TCP og UDP. Den kontrollerer derefter VPN-forbindelsen på ny og kræver en frisk tildeling af samme port for begge protokoller, før den åbner igen.

Efter en tidligere bekræftet tildeling kan hjælperen prøve igen efter 0,25, 0,5 og 1 sekund. Ved fortsatte afvisninger stiger ventetiden til 6, 12 og højst 18 sekunder. En afvisning i selve NAT-PMP-svaret giver altid den lange ventetid. Forskellen på en afvist UDP-forbindelse og et manglende svar er beskrevet i [Linux udp(7)](https://man7.org/linux/man-pages/man7/udp.7.html#ERRORS).

## 0.2.49 · Stabil fornyelse af MediaSeeds port

Ved et manglende svar fra den separate NAT-PMP-port prøver hjælperen igen på den samme VPN-forbindelse. En allerede bekræftet port kan bruges frem til sikkerhedsmargenen på ti sekunder. Først når både TCP og UDP er bekræftet på samme port, får porten en ny udløbstid. Første tildeling kræver fortsat begge svar.

Et afslag, en modstridende port, en ændret udgangsadresse eller en forkert rute lukker adgangen. Det samme gælder, når den løbende kontrol af profilen eller dens tilladelse bortfalder. Opdateringen udskifter den tidligere porthjælper automatisk og kan kortvarigt sætte MediaSeed på pause, mens porten bekræftes. Den valgte VPN-profil og køen bevares.

Tidsgrænser og genforsøg følger principperne i [RFC 6886](https://www.rfc-editor.org/rfc/rfc6886.html#section-3.3) og [Protons beskrivelse af portfornyelse](https://protonvpn.com/support/port-forwarding-manual-setup).

## 0.2.48 · Start af porthjælper

Porthjælperen bruger to lokale logfiler på højst 1 MiB hver, så Docker kan starte den med standardkomprimering. Udskiftningen kræver ingen ændring i den valgte VPN-profil.

## 0.2.47 · Genopret MediaSeeds port

Hvis Gluetun svarer med port 0 på en aktiv, separat Proton-forbindelse, venter MediaVPN 75 sekunder. Appen prøver derefter at forny en særskilt NAT-PMP-port til den valgte MediaSeed-klient. Det kræver en startet profil med portvideresendelse, frisk VPN-status og en bekræftet udgangsadresse. Profilen må ikke være delt med gatewayen. Den normale port får forrang, så snart den er tilbage.

Under **Forbindelser** viser profilen, når MediaSeed bruger en separat port. Et manglende svar fra Gluetun, forkert tunnel, uoverensstemmende adresser, manglende tilladelse eller udløbet måling blokerer klienten. Ingen genstart af WireGuard kræves. Du kan stoppe profilen eller fjerne tilknytningen som før.

Den eksisterende, kildekontrollerede gatewaykomponent kører kun med sin egen indstillingsmappe og statusmappe i profilens netværk. Den fornyer TCP og UDP gennem tun0, kræver samme tildelte offentlige port og fjerner kun sine egne to regler ved ophør. Den har ingen adgang til Docker-soklen, profildata eller mediefiler. Pakken leverer komponenten ved ny installation og opdatering.

## 0.2.46 · Kontrollér forbindelsen og domænet

Vælg en forbindelse og **Kontrollér rute og håndtryk** som administrator. Profil, observeret udgangs-IP, port og seneste målte WireGuard-håndtryk vises hver for sig. For en tilknyttet MediaSeed spørger vi torrentklientens egen netværksstak om ruten til en dokumentationsadresse. Opslaget sender ingen pakker. Klientens VPN-binding og identitet skal passe både før og efter. Kontrollen ændrer ingen downloadindstillinger og åbner ingen ny tunnel.

I Docker-drift måler den eksisterende, kildekontrollerede relay-pakke tidspunktet via WireGuard i profilens netværk. Første måling kan kræve, at pakken bygges automatisk. Den midlertidige, skrivebeskyttede hjælper har kun NET_ADMIN i den pågældende netværkskontekst, ingen værtsmapper og ingen Docker-socket. Den fjernes efter målingen. På en vært uden en målbar grænseflade står der **Ikke målt**. En ruteprøve erstatter aldrig den løbende kontrol før download.

**Domæne til …** åbner hele Cloudflare-guiden med appen valgt. Det er valgfrit. Du kan fortsat bruge appens lokale adresse. Gennemgå eksisterende domæner, zone og profil før aktivering. Med MediaHub 0.6.114 vises resultat for DNS, lokal appkontakt, gateway og seneste offentlige forespørgsel særskilt. En ældre Hub kan mangle målinger. Eksisterende Cloudflare-tunneler forbliver adskilt fra Proton-gatewayen.


## 0.2.45 · Søgning med filter og fillister

MediaSeed kan sortere op til 10.000 søgeresultater og vælge et minimum af seedere, inden den aktuelle side vises. Et resultat kontrolleres mod den oprindelige kilde inden tilføjelse. Højst seks offentlige emner deler én kort, isoleret måling gennem VPN. Feltet med filer viser kun navne og størrelser fra modtagne metadata. Det midlertidige svar sendes til MediaSeed uden at skrive filnavne i Docker-loggen. Private kilder springes over. Aktiviteten henter ingen fildata og ændrer ikke køen.

## 0.2.44 · Skrivebeskyttet måling

Hjælpecontaineren får den offentlige identifikator gennem standardinput. Docker afviste filoverførsel til en skrivebeskyttet container, også når destinationen var midlertidigt lager. Den nye vej bevarer skrivebeskyttelsen og fjerner målingen efter brug.

## 0.2.43 · Tilgængelighed fra MediaSeeds søgning

En bruger kan undersøge et offentligt søgeresultat, før det tilføjes. MediaVPN kontrollerer først klienten og tunnelen. Hvis der ikke er en aktuel observation i klienten, starter en kortvarig hjælpecontainer fra MediaVPNs eget image. Den deler kun tunnelens netværk, bruger tun0 og har ingen mediemapper, ingen Docker-socket og ingen gemte profiler. En søgning i det offentlige DHT-netværk kan vise den offentlige torrents identifikator til andre deltagere via VPN. Private torrentfiler sendes ikke til denne måling.

Der måles i op til 16 sekunder uden fildownload. Kaldet kan også bruge tid på at læse søgeresultatet og starte målingen. En ukendt status kan skyldes manglende svar. Klienten ændres ikke. En installation uden den verificerede tunnel kan ikke måle. Den administrerede installation bruger Docker-værtens standardnavn for appcontaineren og medtager libtorrent i imaget. Den almindelige forhåndsvisning har fortsat ingen adgang til Docker-værten.

## 0.2.42 · Aktuel pladsstatus

MediaSeed kan hente en frisk optælling af torrentkøen, når RSS skal reservere plads. SSO og integrationstest kan igen starte uden Docker-klienten. Den administrerede drift kontrollerer fortsat Docker-fejl og afviser ukendte tilstande.

## 0.2.41 · Verificeret genforbindelse

MediaVPN kontrollerer den valgte VPN-profil og torrentklientens faktiske netværk igen, inden klienten starter efter en udskiftning. Ved uoverensstemmelse ryddes gammel status. Kun den administrerede klient udskiftes. Dens kø, filer og brugerens pauser bevares i de eksisterende datamapper. Det fælles Duck Pond-tema følger også med ved separat opdatering.

## 0.2.40 · Tilføj fra søgeresultater

MediaSeed kan åbne et søgeresultat, selv når qBittorrents plugin svarer med et magnetlink efter opslag på en detaljeside. Kontrollen af magnetens hash, søgningens ejer, den midlertidige torrentfil og den valgte VPN-rute gælder fortsat. Brugeren bekræfter altid tilføjelsen i MediaSeed.

## 0.2.39 · Søgning fra MediaSeed

MediaSeed 0.1.48 kan bruge qBittorrents søgeplugins gennem den tilknyttede klient. Kræver en verificeret VPN-rute. Den godkendte liste over standardplugins er knyttet til en bestemt kildeversion. Eksisterende plugins og fravalg bevares ved opdatering.

## 0.2.30 - verify the Plex lease owner

Plex forwarding checks its own lease helper instead of the torrent helper. A verified Plex-only lease can now be applied and advertised by Plex when torrent forwarding is absent. Stopped or stale Plex helpers remain unverified.

## 0.2.29 - independent Plex remote access

Plex can use a separately renewed Proton TCP port without Cloudflare credentials or public web domains. A Plex-only gateway starts no web listener and retains the existing VPN profile, app assignments and stored domains. MediaHub 0.6.41 controls this independent choice; fresh installations and older settings use the same additive configuration path.

## 0.2.28 — status reads and connection workflows

Connection creation is split into configuration, usage and review. Apps can be selected during creation or later on their connection card. The review explicitly distinguishes saving a stopped connection from starting one for selected apps. Existing assignments require confirmation before a move. Gateway setup is accessible from each profile and keeps the existing Traefik/Cloudflare guide and selected-profile configuration.

The supervisor batches preferences, torrent list, transfer and version observations in one client operation. Ordinary reads do not reconcile containers; a bounded seven-second read cache still checks current namespace health. Mutations invalidate observations and revalidate client binding/preferences. Display snapshots expire after ten seconds into an unverified state. Concurrent Hub identity reads coalesce only while in flight; mutations and logout receive fresh checks.

Profile cards render independently of Hub app assignments. Temporary assignment failures disable that portion rather than hiding the connection list. Existing profiles, keys, app bindings and gateway settings are unchanged on upgrade. No additional runtime privileges or packages are required. Verification is local and synthetic, without starting live tunnels.

mediavpn 0.2.23 preserves keyboard focus and open row menus during automatic refresh. Profile detail disclosures retain their state when old DOM nodes are detached.

MediaVPN 0.2.22 matches the supplied MediaHub dock reference: thin accent frame and top edge, accent rail beside each icon, muted inactive labels and a bordered selected button. App-specific destinations and navigation inheritance remain.

MediaVPN 0.2.21 matches the MediaHub Apps 1440-pixel content width, keeps a stable text scale, and bounds VPN profile cards to 440 pixels. The 56-pixel header, icon navigation, active states and theme variants follow the Hub. A Back to MediaHub button chooses the configured LAN/browser Hub origin from the access context; standalone apps hide it. Navigation follows the signed-in MediaHub user (sidebar, topbar, top/bottom dock or launcher); Settings can save an app-specific override or restore inheritance. Overrides are stored per account in an additive SQLite table without changing theme preferences, profiles or credentials. Standalone navigation preferences are browser-local. Isolated Chromium verified all five layouts at widths 320–3840 pixels; this does not constitute a live installation check.

Verified runtime observations match the active public IP against
[Proton's published geofeed](https://ip.me/static/geofeeds/geofeed-mm.csv),
following [FjordVPN's location approach](https://github.com/qlerup/fjordvpn/blob/main/relay/observer.py).
The bounded HTTPS feed is cached for six hours, with a one-minute retry backoff.
No user IP is sent in the lookup request. The most specific matching network
supplies an ISO country code; missing, expired or unavailable data means unknown.
Generic GeoIP and profile names are not used as fallback. This supports Proton
exit addresses; other providers remain unknown unless listed in that feed.
MediaSeed receives the country and check timestamp only when its route is ready.
Location failure does not alter VPN readiness. Country does not prove physical location.

Independent MediaHub-family VPN profile manager, using FjordVPN as a functional reference, not copied application source. MediaHub Core/Agent and existing VPN installations are not required or modified.

## Current Scope

- Local administrator setup/login, session cookies, CSRF and same-origin writes.
- Multiple WireGuard profiles, bounded file upload, duplicate-key rejection, start/stop/remove.
- Full IPv4 tunnel, public IP endpoint and a restricted configuration grammar; shell hooks and arbitrary directives rejected.
- Per-profile Gluetun container with firewall enabled, no published ports, only NET_ADMIN and TUN device.
- Status requires a running container, a successful Docker healthcheck no older than 90 seconds, live Gluetun control status, public IPv4 and an active tun0 with IPv4. The Gluetun public-IP report is not an independent leak test.
- Optional Proton NAT-PMP forwarding is a persistent profile setting. Generate the WireGuard profile with NAT-PMP enabled at Proton. Its assigned port is read from Gluetun. For a dedicated MediaSeed profile the independent lease above can also verify a replacement port after a confirmed zero response. Changing this setting stops the profile; Start recreates its container if necessary.
- A bounded supervisor reconciles desired profiles and the selected MediaSeed client every five seconds. It creates a separate qBittorrent container in the selected VPN namespace, binds it to tun0, disables UPnP and synchronizes the assigned port. Missing health or port stops that client. VPN namespace changes recreate it with the same named configuration/download volumes. The original isolated client is retained stopped for rollback.
- MediaSeed integration uses a separate owner-only token file, not VPN credentials or Docker socket sharing. The machine API only permits a fixed list of torrent operations; no arbitrary Docker commands, paths, WebUI proxy or destructive file removal are accepted. Mount only the token file read-only into MediaSeed and configure MEDIASEED_VPN_URL and MEDIASEED_VPN_TOKEN_FILE.
- Standard preview saves profiles but cannot start VPNs. The privileged runtime must be deliberately enabled.

**Remaining verification/features:** independent egress/IPv6 leak tests, live stop/restart/port-change tests, TCP relay and generic app installation/update. MediaSeed attachment currently supports the existing mediaseed-preview Compose project with named volumes; other installations are rejected. Do not claim full FjordVPN parity. A saved/healthy profile alone does not prove that another app is attached.

Managed MediaHub login is optional. Set `MEDIAVPN_HUB_URL` and `MEDIAVPN_BASE_URL`
to trusted HTTPS origins, register `org.mediahub.mediavpn` at that origin in
MediaHub's `MEDIAHUB_SSO_APP_URLS`, and mount only the public hub CA with
`MEDIAVPN_HUB_CA_FILE`. The `compose.hub.yaml` overlay adds a TLS proxy on
`MEDIAVPN_TLS_PORT` (default 18803), using a separate app certificate/key in
`MEDIAVPN_TLS_PATH` and public CA file `MEDIAVPN_HUB_CA_PATH`. Keep existing runtime
overrides and protected data mounts. The restricted machine API can retain HTTP
18802 on the trusted network; browser SSO requires HTTPS. Never share the hub
private key with the app or proxy.
Set `MEDIAVPN_HUB_BROWSER_URL` when browser login uses a different public HTTPS
hub origin. It defaults to `MEDIAVPN_HUB_URL`; server-side identity checks always
use the verified `MEDIAVPN_HUB_URL`.
Saving an app domain in MediaHub settings updates the opening and SSO callback
origin together. MediaVPN reads the registration over verified TLS; the local
host and the currently registered domain are accepted. DNS, HTTPS and proxy
routing must already point to this app. Reset restores the configured local
HTTPS origin. Proxies must preserve the original Host header.

Opening the managed app automatically starts state/PKCE hub login if its app
session is missing. No separate app account or first password login is needed.
Every authenticated request checks the hub session and current app permissions.
App administrators can change runtime state; users and viewers can only read.
Managed mode disables local setup/password login while retaining existing local
accounts and profiles for rollback. Without `MEDIAVPN_HUB_URL`, standalone login
continues to work. Login does not attach MediaSeed to MediaVPN.

## Preview Installation

```sh
docker compose up -d --build
```

Open http://127.0.0.1:18802 and create a local administrator. For a trusted LAN, configure MEDIAVPN_BIND and matching MEDIAVPN_BASE_URL. Use HTTPS before uploading real VPN keys over an untrusted network. No VPN or Docker-host control is enabled by this command.

The named appdata volume contains accounts and profile keys. Never delete it to upgrade. WireGuard keys are plaintext in owner-only files (0600), not encrypted at rest; the database is also owner-only. Protect the host and backups. Do not submit real keys to a preview deployed over plain HTTP.

## Opt-In Runtime

The runtime overlay grants the web process access to the Docker socket and runs it as root. This is effectively Docker-host control, despite runtime code only selecting MediaVPN-labelled containers. It is not a security sandbox. Enable only on a dedicated, trusted app host with HTTPS, protected backups and /dev/net/tun already configured.

Provision a separate protected Linux directory, e.g. /opt/mediavpn-data (0700). Set MEDIAVPN_HOST_DATA to its absolute path and pre-pull the configured Gluetun image. The host path must match the app's /data bind mount: do not use a remote Docker daemon. Runtime overlay switches away from preview's named volume; it does not migrate preview accounts or keys automatically.

```sh
docker pull qmcgaw/gluetun:v3.40.0
docker compose -f compose.yaml -f compose.runtime.yaml config --quiet
docker compose -f compose.yaml -f compose.runtime.yaml up -d --build
```

Each new profile is saved stopped. Start only through its explicit Start action. Desired started profiles are restored by the supervisor. Installing MediaVPN or starting a profile does not attach MediaSeed. Select MediaVPN and a profile explicitly inside MediaSeed, then save that choice. MediaSeed requires an observed forwarded port. Stopping the profile makes the managed torrent client unavailable and the supervisor stops it. Disconnecting inside MediaSeed disables the integration and removes the owned client container with `v=False, force=False`, preserving configuration/download volumes and leaving the VPN profile independent. MediaVPN can then be removed while MediaSeed remains installed. Removing a profile first stops/removes its owned tunnel; failures preserve the key. Profile keys cannot be downloaded through the API.

## Tests And Upgrade

### Native RSS integration

The restricted client RPC permits only MediaSeed-owned RSS item paths and NordicBytes HTTPS feed/torrent addresses. Metadata downloads run in the VPN client, reject redirects and cap torrent files at 4 MiB. Native RSS auto-download rules stay disabled; MediaSeed applies date/history approval, imports stopped, then starts an exact returned hash under a fresh gate. The native shared queue is configured for eight active downloads. Other RSS providers are rejected until their download boundaries are implemented. Existing feeds are not activated during deployment.

```sh
python -m pytest tests -q
```

Tests use synthetic keys and fake runtime objects. No live VPN access or traffic is involved. UI tests require Playwright and Chrome.

Upgrade with a new app image and the same data mount. Keep the previous image tag for rollback; no automatic destructive data migration. Preserve running VPN containers and data when rolling back. Do not use compose down -v. Docker runtime and Gluetun image versions should be reviewed before production use.
# Automatisk Proton-servervalg

Belastningsdata kræver adgang til Protons API. Den nuværende integration har
ingen Proton-kontosession; WireGuard-nøglen giver ikke API-adgang. Et HTTP
401/403-svar vises derfor som krav om API-godkendelse (`loadStatus` er
`authorization_required`), og automatisk valg bruger målt svartid. Ukendt
belastning behandles aldrig som 0 %. Andre datakilde-fejl vises særskilt som
utilgængelige data. En ny WireGuard-konfiguration løser ikke API-godkendelsen.

Upload en separat Proton WireGuard-profil med NAT-PMP aktiveret, og markér
Proton port-forwarding. Under profilens **Servervalg** kan administratoren vælge
automatisk valg i et bestemt land, automatisk valg på tværs af lande eller
beholde serveren fra konfigurationen. Dialogen viser de bedste målte lande
med servernavn, belastning og svartid. Automatisk og konfigurationens server vælges med knapper, ligesom anbefalede lande. Alle lande kan findes i en søgbar knapliste under Alle lande. Anbefalinger måles
fra MediaVPN-værten og caches i ét minut. De ændrer aldrig en aktiv tunnel.
Servervalg stopper kort den tilknyttede torrentklient og tunnelen. En aktiv eller ønsket startet profil genforbindes automatisk af supervisoren; en stoppet profil forbliver stoppet. Det gemte startønske overlever app-genstart. MediaSeed bliver bundet til den nye tunnels netværk og får dens verificerede NAT-PMP-port uden at ændre torrenternes start/stop-valg.

Ved start måles to TCP-forbindelser til port 443 på op til 24 udvalgte
P2P/WireGuard-endpoints i landet. Med belastningsdata måles de mindst belastede kandidater først; laveste belastning prioriteres, derefter gennemsnitlig svartid. Uden data vælges kandidater tilfældigt og rangeres efter svartid.
Globalt valg (`auto_country="*"`) måler en kandidat fra hvert tilgængeligt land (maksimalt 256 lande); når kataloget indeholder højst 24 lande, måles op til to kandidater pr. land. Ved kendt belastning prioriteres landets mindst belastede kandidat. Op til 24 samtidige målinger holder ventetiden nede. Det er den bedste blandt de målte endpoints, ikke en garanti for den bedste server i hele kataloget.
TCP-målingen viser ikke downloadhastighed; belastning kommer separat fra Proton. Serveren beholdes,
mens tunnelen kører; et nyt start efter stop foretager et nyt valg.
Ingen svar eller en ugyldig serverliste giver en fejl, uden automatisk fallback
til en uverificeret forbindelse. MediaSeeds eksisterende VPN-kontrol bevares.

Den offentlige [Gluetun-serverliste](https://github.com/qdm12/gluetun-servers)
hentes via HTTPS, begrænses til 2 MiB og caches i seks timer. Kun offentlige
IPv4-adresser, Proton-hostnavne og P2P-servere med gyldige WireGuard-public keys
bruges. Kataloger ældre end 120 dage afvises. Private keys sendes aldrig med
forespørgslerne. En afledt lokal `.auto.conf` med adgang 0600 bruges til tunnelen;
den uploadede `.conf` bevares. Profiler med PresharedKey kan kun bruges manuelt.
Den samme private key må ikke bruges samtidigt på en anden maskine.

Manual MediaSeed imports can explicitly choose immediate start or pause. The integration upload defaults to `start=false`; `start=true` passes consistent `stopped=false` / `paused=false` flags. RPC imports accept only matching true/false mode flags. Both modes retain the fresh readiness check under the controller lock before qBittorrent delivery. RSS imports remain paused until their existing per-item approval.

MediaSeed automatic cleanup imports may include one validated `MediaSeed-Cleanup-<24 lowercase hex>` tag. Upload and magnet RPC preserve that marker. `setShareLimits` additionally permits exactly `ratioLimit=-1`, `seedingTimeLimit=-1`, `inactiveSeedingTimeLimit=-1` so MediaSeed can enforce combined goals without native early stops. Existing finite policy validation and the readiness gate are preserved; this does not select a VPN or change its configuration.

Torrent imports and `setShareLimits` use `shareLimitAction=Stop`, including compatibility with callers that omit it. qBittorrent 5.2 requires this field for share-limit changes. Other native actions are rejected; only an explicit `torrents/delete` request with its validated `deleteFiles` flag may remove content.


Serveranbefalinger viser målt svartid og rapporteret belastning separat. Automatisk valg prioriterer laveste belastning blandt de målte, tilgængelige kandidater, derefter svartid. Belastning matches på IPv4-endpoint og WireGuard-public key fra Protons API; begge servere skal være aktive og P2P-egnede. Data caches højst ét minut. Hvis API-adgang eller data mangler, står belastning som Ukendt, og valget bruger kun svartid. En WireGuard-fil giver ikke i sig selv adgang til Protons konto-API; der gemmes ingen Proton-loginoplysninger. Opdater anbefalinger genhenter katalog og belastningsdata og måler igen uden at skifte den aktive server. IPv4 og P2P/port-forwarding er faste krav ved automatisk valg.

Latency probes run in the MediaVPN app process on its ordinary Docker bridge, not in the Gluetun tunnel or the attached client's network namespace. Recommendation refresh changes neither VPN selection nor attached-client settings. Beta verification compared the app's direct public egress with the active VPN's public IP and confirmed separate egress paths.

Country flags normalize historical region aliases and Proton's country-name variants to current ISO codes in both apps. All 145 country names in the checked public Proton catalog are covered by SVG-existence regression tests. Recommendation responses include totalCountries, and the UI states coverage and that endpoint selection remains a sample.

Managed MediaHub Overview reads `GET /api/hub/overview` with a short-lived, package-bound SSO bearer scoped to `overview`. Current hub session and app role are verified for every request. The response contains up to 100 profile names, actual connection states/countries, automatic selection mode and the supported MediaSeed consumer binding/protection state. It exposes no WireGuard keys and never changes tunnels or clients. Overview grants do not create app sessions.

## Resource limits (0.2.15)

Recreated MediaSeed torrent clients inherit the approved source container RAM, swap, CPU quota/NanoCPU and CPU affinity. MediaHub uses the `org.mediahub.resources.client-limits=1` image capability to enable persistent app resource editing. No tunnel or running client is changed merely by upgrading Core; this app remains independently updated.

### Theme-colored tab icon (0.2.16)

The image Content Security Policy permits the generated SVG data favicon, so local theme choices and inherited MediaHub appearance update the browser tab icon. Script, style and connection policies remain same-origin only. Applies on fresh installs and ordinary app updates without configuration or database changes.

### Cached source builds (0.2.17)

The Docker build extracts a stable manifest of runtime and build dependencies from pyproject.toml in a separate stage. Release versions, static assets and application code do not change this manifest. Unchanged dependencies can therefore reuse their installed Docker layer. Dependency changes invalidate that layer automatically. The application package is installed separately with --no-deps --no-build-isolation --no-index using the already installed build tools, preserving package metadata and bundled assets without dependency downloads during that step.

This applies on fresh installs and upgrades through the existing source update path; no new files, packages, mappings or migrations are required on the host. The first build creates the new cache layers, and later builds benefit while those layers remain cached. User configuration, credentials and data mounts are unchanged. Real update timing depends on cache availability, downloads and host capacity; it has not been benchmarked on the running server.


## MediaSeed checksum checking (0.2.18)

The authenticated integration advertises `torrentCapabilities: ["recheck"]` and permits `torrents/recheck` for one validated 40- or 64-character torrent hash. Wildcards, batches, deletion flags and arbitrary fields remain rejected. Existing VPN readiness, machine authentication and fail-closed checks remain enforced. MediaSeed pauses and confirms the selected torrent before requesting the asynchronous checksum check; no download is started by this operation.

Fresh installations and existing configuration use the same additive capability; no credential, profile, torrent data or storage migration is required. MediaVPN can be updated independently of Core and MediaSeed. Existing checking/download limits are preserved.


The dedicated machine-authenticated GET/PUT `/api/integration/queue` accepts only an integer `maxActiveDownloads` from 1–100. It keeps queueing enabled and does not expose arbitrary native preferences. The desired value is saved atomically with existing Seedbox settings and verified against the client. Reconciliation uses the saved value (default eight for older installations); profile changes, tunnel recreation and app restarts retain it. Failed verification is reported, and the saved desired value can converge on the next verified reconciliation. File checking keeps its separate native limit.


### App assignments per VPN profile (0.2.27)

Select installed apps directly on each Connection card. Multiple apps may use one
profile; each app has one selected profile. Moving an app changes only that app.
The Apps and domains tab is temporarily hidden; stored web/domain configuration
and the Cloudflare view are retained. MediaSeed requires a NAT-PMP profile.

Plex and Jellyfin use isolated app relays per provider. Private LAN UDP relay ports
are allocated automatically from 18805?19804, avoiding the legacy relay port.
Provider keys never leave MediaVPN. Relays use separate generated identities and
only their selected provider namespace. Stopping one provider affects its own apps.
A newly selected app stays blocked while its provider or relay is unverified.

Fresh installs create relay settings on demand. Upgrades preserve existing keys,
profiles and the legacy shared gateway identity. Profile relay ports and Core app
assignments persist across restarts. No new host packages or mounts are needed;
provider containers automatically reconcile their approved private LAN mapping.
Update MediaHub Core to 0.6.39 together with this MediaVPN release.

Remove app assignments is an explicit reset, never an automatic upgrade action.
It stops MediaSeed's torrent client and restores Plex/Jellyfin's normal network,
while retaining VPN configurations, domains, app data and media. Failed removals
are reported individually and can be retried.

Tests cover fresh/legacy settings, independent ports and keys, scoped lifecycle,
assignment persistence, removal, authentication/CSRF and mobile/desktop controls.
Synthetic tests do not prove provider egress or physical network reachability.

### Navigation follows MediaHub

The app shell uses MediaHub's theme-dependent dock and top-navigation geometry,
active colors, icon framing and stroke weight. Edge Signal decorations only apply
to Edge Signal. Legacy app tabs no longer override the shared navigation. Managed
accounts inherit MediaHub appearance and navigation; explicit per-app overrides
remain available, with Follow MediaHub restoring inheritance. Updated CSS/JS URLs
invalidate old cached shell assets on upgrade; no settings migration is needed.

Local isolated-browser verification compares computed dock/topbar styles with
MediaHub's actual frontend CSS for five looks, and checks all five navigation
layouts at 320, 1440 and 3840 pixels. No live deployment is implied.


### NAS mounts from MediaHub

From 0.2.31, approved `nas-<id>` MediaSeed storage views use one-way `rslave` bind propagation in the VPN torrent client. NAS reconnections remain visible without changing the VPN namespace, client identity or existing local media mounts. MediaHub 0.6.59 prepares the shared view; the image advertises `org.mediahub.mediavpn.nas-storage=rslave-v1`.
