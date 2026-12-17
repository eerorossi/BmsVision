# BmsVision

Lukee Vision LiFePO4 -akkujen (Tuner168-Bluetooth-BMS, esim. **LFP12-100SEV-BT**) tiedot
Bluetoothilla ja julkaisee ne Home Assistantiin **MQTT discoveryllä**. Jokainen akku näkyy
Home Assistantissa omana laitteenaan valmiine sensoreineen. Sovellus pyörii Docker-kontissa.

Sovellus **vain lukee** akkua. Se ei kirjoita BMS:lle mitään.

## Mitä Home Assistantiin tulee (per akku)

| Entiteetti | Tyyppi | Huomio |
|---|---|---|
| Jännite (V) | sensori | pakan jännite |
| Virta (A) | sensori | **+ lataus, − purku**, tarkkuus noin ±10 % |
| Teho (W) | sensori | jännite × virta |
| Varaustaso (%) | sensori | BMS:n SOC |
| Lämpötila 1, 2 (°C) | sensori | BMS:n anturit |
| Lämpötila 3 (°C) | sensori | piilotettu oletuksena, on havaittu aina samaksi kuin 2 |
| Pienin / suurin kennojännite, kennojen ero (mV) | sensori | kennojen tasapaino |
| Kenno 1…n (mV) | sensori | diagnostiikka |
| Lataus sallittu | binäärisensori | johdettu suojauslipusta, ks. alla |
| Lataus käynnissä | binäärisensori | BMS:n tilarekisteri (valmistajan apin "CHGMOS") |
| Purku käynnissä | binäärisensori | BMS:n tilarekisteri (valmistajan apin "DHGMOS") |
| Suojaus aktiivinen | binäärisensori | BMS on suojaustilassa (esim. kylmäsuojaus) |
| Jännite-, virta-, lämpötilavika, kennojen epätasapaino | binäärisensori | BMS:n vikalippu, diagnostiikka |
| Terveys (SOH, %) | sensori | diagnostiikka |
| Syklit | sensori | latausjaksojen määrä, diagnostiikka |
| Suurin latausvirta (A), suunniteltu kapasiteetti (Ah) | sensori | diagnostiikka |
| Liput (raaka) | sensori | diagnostiikka, esim. `8004/0400` |
| Viimeisin päivitys | aikaleima | diagnostiikka |

Akku näkyy `unavailable`-tilassa, kun sitä ei saada luettua (`OFFLINE_AFTER_FAILURES`
peräkkäistä virhettä) tai kun sovellus ei ole käynnissä.

### Lataus- ja purku-FET:n tila

BMS:ssä ei ole erillistä FET-rekisteriä. Valmistajan oma appi (VIRC) näyttää "CHGMOS On" ja
"DHGMOS On" suoraan tilarekisteristä `0x19`: alatavu `01` = lataus, `02` = purku, `04` =
suojaus. Tässä sovelluksessa tilat tulevat samasta rekisteristä, joten ne vastaavat appia.

- **Lataus käynnissä** ja **Purku käynnissä** kertovat, että BMS ilmoittaa virran kulkevan
  kyseiseen suuntaan.
- **Lataus sallittu** on pois päältä, kun BMS:n kylmäsuojaus on päällä (liput `0x0004` /
  `0x0400`). Tämä on päätelmä havainnoista: kylmäsuojauksessa ollut akku ei ottanut latausta
  eikä tasannut jännitettä toisen akun kanssa, ja suojaus vapautui noin +3 °C:ssa. Muita
  suojauksia (ylijännite yms.) se ei tunnista.

## Vaatimukset

- Linux-kone, jossa on Bluetooth ja **BlueZ** (esim. Khadas VIM3 + Ubuntu). BlueZ ajaa
  Bluetoothia isännällä, kontti puhuu sille D-Busin kautta.
- Docker ja Docker Compose.
- MQTT-broker (esim. Mosquitto) ja Home Assistantin **MQTT-integraatio** kytkettynä samaan
  brokeriin.

## Käyttöönotto

```bash
git clone https://github.com/eerorossi/BmsVision.git
cd BmsVision
cp .env.example .env
nano .env                       # akkujen osoitteet ja MQTT-asetukset
docker compose up -d --build
docker compose logs -f
```

Akkujen Bluetooth-osoitteet löytyvät skannaamalla (`bluetoothctl scan on`); akkujen nimi on
muotoa `X12100…`. Jos puhelinsovellus on yhteydessä akkuun, se ei näy skannauksessa.

Lokissa pitäisi näkyä:

```
Connected to MQTT broker localhost:1883
akku1: LFP-BLE-4S-100A B03T01
akku1: online (13.49 V, 0.0 A, SOC 99 %)
```

Home Assistantiin ilmestyvät laitteet `akku1` ja `akku2` (Asetukset → Laitteet ja palvelut →
MQTT). Entiteettien nimet tulevat laitteen nimestä, esim. `sensor.akku1_jannite`.

## Asetukset (`.env`)

| Muuttuja | Oletus | Kuvaus |
|---|---|---|
| `BATTERIES` | – (pakollinen) | `nimi=BLE-osoite`, pilkulla erotettuna |
| `MQTT_HOST` | – (pakollinen) | brokerin osoite |
| `MQTT_PORT` | `1883` | |
| `MQTT_USER`, `MQTT_PASSWORD` | tyhjä | |
| `MQTT_TLS` | `false` | |
| `POLL_INTERVAL` | `60` | sekuntia kierroksen alusta seuraavan alkuun (väh. 10) |
| `CONNECT_TIMEOUT` | `20` | Bluetooth-yhteyden aikaraja (s) |
| `POLL_TIMEOUT` | `60` | yhden akun koko lukemisen aikaraja (s) |
| `OFFLINE_AFTER_FAILURES` | `3` | montako epäonnistunutta lukua ennen kuin akku merkitään offline |
| `BLE_ADAPTER` | oletus | esim. `hci1`, jos koneessa on useampi sovitin |
| `HA_DISCOVERY_PREFIX` | `homeassistant` | sama kuin HA:n MQTT-integraatiossa |
| `BASE_TOPIC` | `bmsvision` | tilatietojen aiheiden alku |
| `LANGUAGE` | `fi` | entiteettien nimet: `fi` tai `en` |
| `MANUFACTURER`, `MODEL` | `Vision`, `LFP12-100SEV-BT` | laitteen tiedot HA:ssa |
| `DB_PATH` | pois | tallentaa raakarekisterit SQLiteen (diagnostiikka), esim. `/data/bmsvision.db` |
| `DB_RETENTION_DAYS` | `14` | |
| `LOG_LEVEL` | `INFO` | `DEBUG` näyttää jokaisen lukemisen |

## Näin se toimii

- **Yksi lyhyt yhteys per luku.** BMS sallii vain yhden Bluetooth-yhteyden kerrallaan. Sovellus
  avaa yhteyden, lukee rekisterit (noin 10–20 s) ja sulkee sen, joten akku on suurimman osan
  ajasta vapaana. **Puhelinsovellus ei yhdistä juuri sillä hetkellä, kun sovellus lukee akkua.**
  Jos haluat käyttää puhelinsovellusta, pysäytä kontti hetkeksi (`docker compose stop`).
- **Kylmäsuojaus.** BMS irrottaa akun latauksesta alle noin 0 °C:ssa ja palauttaa sen noin
  +3 °C:ssa. Rinnankytketyistä akuista kylmempi voi olla pois käytöstä pitkään, kun toinen
  ottaa koko latausvirran.
- **Epäkelvot lukemat hylätään.** Jos rekisterit eivät läpäise CRC-tarkistusta tai arvot ovat
  mahdottomia (esim. 0 V), lukema lasketaan virheeksi eikä mitään julkaista.
- **Uudelleenyhteys.** MQTT-yhteyden katketessa sovellus yrittää uudelleen ja julkaisee
  tuoreimmat tiedot heti yhteyden palattua. Kun Home Assistant käynnistyy, kaikki julkaistaan
  uudelleen.
- **Terveystarkistus.** Kontti on `healthy`, kun vähintään yksi akku on luettu viime aikoina.

## Rekisterikartta

BLE-moduuli (Tuner168) on läpinäkyvä silta BMS:n Modbus RTU -rajapintaan (osoite 1, funktio 03,
palvelu `0x1000`, kirjoitus `0x1001`, ilmoitukset `0x1002`). Rekisterit ja niiden varmuus on
kuvattu tiedoston [`src/bmsvision/protocol.py`](src/bmsvision/protocol.py) alussa. Tiedot on
selvitetty kokeilemalla oikeilla akuilla ja verrattu Victron SmartShuntin lukemiin; valmistaja ei
julkaise protokollaa.

Osa rekistereistä (SOH, syklit, vikaliput, latausvirta, kapasiteetti) on luettu valmistajan
VIRC-apin (v1.3.0) koodista. Jos haluat tutkia rekistereitä itse, laita `DB_PATH` päälle ja
kerää raakarekisterit tilanteista, joissa suojaus laukeaa.

## Vianmääritys

| Oire | Syy ja korjaus |
|---|---|
| `BleakDeviceNotFoundError` | Akku ei mainosta: puhelin tai joku muu on yhteydessä siihen, tai akku on kantaman ulkopuolella. Sulje puhelinsovellus. |
| `org.bluez.Error.InProgress` | Toinen Bluetooth-skannaus tai yhteys on kesken samalla sovittimella. Älä aja muuta BLE-ohjelmaa samaan aikaan. |
| `AccessDenied` / `AppArmor policy prevents...` | Ota `security_opt: apparmor=unconfined` käyttöön `docker-compose.yml`:ssä. |
| `FileNotFoundError ... system_bus_socket` | `/var/run/dbus` ei ole liitetty konttiin tai BlueZ ei ole käynnissä (`systemctl status bluetooth`). |
| Entiteettejä ei näy HA:ssa | Tarkista, että HA:n MQTT-integraatio käyttää samaa brokeria ja että discovery-etuliite täsmää (`HA_DISCOVERY_PREFIX`). Lokista näkyy `Connected to MQTT broker`. |
| Akut `unavailable` | Katso `docker compose logs`: `read failed` -rivit kertovat syyn. |
| `Configuration error: ...` | Korjaa `.env` virheilmoituksen mukaan. |

## Kehitys

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest          # yksikkötestit, mukana oikea MQTT-broker (amqtt) julkaisijan testeissä
ruff check .
```

Testit käyttävät oikeilta akuilta luettuja rekisteridumppeja (`tests/conftest.py`).

## Tunnetut rajoitukset

- FET-tilat ovat BMS:n tilalippuja, eivät mitattu FET:n asento (valmistajan appikaan ei lue
  muuta).
- Täyden latauksen kapasiteetti (`0x1F`–`0x20`) puuttuu: arvo on 0, eikä sen yksikköä tiedetä.
- Virran yksikkö (0,1 A) on varmistettu shuntilla noin ±10 %:n tarkkuudella.
- Lämpötila-anturien sijaintia akussa ei tiedetä.
- Mukana ei ole Home Assistantin REST API -toteutusta; MQTT discovery valittiin, koska
  entiteetit säilyvät uudelleenkäynnistyksissä ja saavat laitteen ja saatavuustilan.
