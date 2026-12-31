# Aura AQ for Home Assistant

I wanted to make it as easy as possible for you to connect your [Aura AQ Hub](https://aura-aq.com/products/aura-hub) to Home Assistant.

Say you want to turn off the living room light from the Hub. You’ve already paired it with Home Assistant and told it which room it’s in. Why would I ask you to do that all over again? :)

So I built a wizard to walk you through the connection. You pair the Hub once and pick the rooms and devices you want on its screen. The Hub takes your Home Assistant areas as its rooms, so the light is already in the right one.

**The integration and the dashboard cards are here, and the code is open.** They’re still in testing, and more cards and features are coming. The Aura Link server code stays private.

## How do I install it?

You need Home Assistant 2026.9.4 or later with MQTT already connected in **Settings → Devices & services**. The Hub signs in to your MQTT broker too, so [give it its own user](#give-the-hub-its-own-mqtt-user). If you don’t have MQTT yet, [start here](https://www.home-assistant.io/integrations/mqtt/).

**Home Assistant 2026.11 or later**

[![Open Aura AQ in your Home Assistant.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=21cncstudio&repository=aura_aq_home_assistant&category=integration)

Click the button above. Or open **Settings → Marketplace** and search for **Aura AQ**. Then click **Install**.

**An older Home Assistant with HACS**

In HACS, search for **Aura AQ**, download it and restart Home Assistant.

**It doesn’t show up in the search?**

In the Marketplace, choose **Add from link** and paste `https://github.com/21cncstudio/aura_aq_home_assistant`. Home Assistant asks you to connect a GitHub account for this. In HACS, open the menu with three dots, choose **Custom repositories**, paste the same address and pick **Integration**.

**No Marketplace and no HACS**

Download `aura-aq-home-assistant.zip` from [Releases](https://github.com/21cncstudio/aura_aq_home_assistant/releases), copy the `custom_components/aura_aq` folder into `custom_components` next to your `configuration.yaml` and restart Home Assistant.

## Give the Hub its own MQTT user

The Hub signs in to your MQTT broker with a username and password. The integration doesn’t read the ones Home Assistant uses. You make a separate user for the Hub and type its username and password once, when you connect it.

If you use the Mosquitto broker app:

1. In Home Assistant, open [**Settings → People → Users**](https://my.home-assistant.io/redirect/users/) and click **Add user**. If you don’t see **Users**, turn on **Advanced mode** in your profile.
2. Make up a username, like `aura-hub`, and a password. Don’t use `homeassistant` or `addons`, Mosquitto keeps those for itself.
3. Turn on **Local access only**, leave **Administrator** off and click **Create**.

If you use another broker, add the user there.

## How do I connect the Hub?

**The connection is local and doesn’t require an Aura Link subscription.**

1. In Home Assistant, open **Settings → Devices & services** and click **Add** on the Aura AQ Hub card. If you don’t see the card, choose **Add integration → Aura AQ** and type the Hub’s IP address. It’s on the Hub’s screen under **Settings → Network**. If you’re setting up a new Hub, tap **Connect** when it asks about Home Assistant, and you’ll see the address right there.
2. Type the username and password you made for the Hub. The broker’s address and port are usually filled in for you. The Hub has to reach that address on your network.
3. The Hub shows an eight-digit code. Type it in Home Assistant, including any zeros at the start.
4. Choose the rooms you want on the Hub, up to eight. If a room already has a different name on the Hub, you can match the two, and the Hub takes the name from Home Assistant. If this leaves you with an extra room, Home Assistant shows you which one and asks before deleting it.
5. Choose what you want to see on the Hub and which lights and switches you want to control from its screen. For now you can select up to 16 lights, switches, sensors or binary sensors in total.

You can skip the devices and come back to them later. To add rooms or choose other devices, open **Aura AQ** in **Settings → Devices & services** and click the gear next to your Hub. To remove a room, use the Hub. Rooms need Hub firmware 0.16.0 or later.

![The Hub’s living room screen showing a pendant light at 60% brightness, an open patio door and a plug that needs control enabled in Home Assistant.](assets/hub-living-room.png)

Take a look at **Media socket**. I can see that it’s on. To switch it off from the Hub, I first have to allow control of that socket in Home Assistant. I can leave the other switches in the room just as they are.

You can move a device to another room on the Hub later. A leak alert from Home Assistant also shows up in the Hub’s event log.

If Home Assistant restarts, the devices you added through it show as unavailable on the Hub until it comes back. Devices paired directly with the Hub’s optional Zigbee coordinator keep working.

The connection works in the other direction too. The Hub can send Aura readings to Home Assistant over MQTT. I’ve also paired a SONOFF S60ZBTPG plug directly with the Hub and switched it off and back on from Home Assistant.

## What about my Home Assistant dashboard?

Once I had my Home Assistant lights and switches on the Hub, I thought, why not bring a little piece of the Hub to my dashboard too?

So I made **Aura Ring**. You can add the whole ring to your dashboard as a single card. Here it is alongside the other two cards I’m testing, **Aura Room** and **Aura Weather**.

![Home Assistant dashboard with Aura Ring on the left, four room cards and a compact weather card in the middle, and the bedroom’s six-hour CO₂ graph on the right.](assets/aura-dashboard.png)

*The readings in these screenshots are examples.*

## Two rooms are yellow. What’s going on?

Look at **Aura Ring** on the left. The bedroom and kitchen are both yellow, for different reasons. CO₂ in the bedroom is up to **963 ppm**. In the kitchen, CO₂ is only **568 ppm**, but humidity and PM2.5 are up. The ring gives you the same overview you see on the Hub.

I don’t know about you, but in the morning I like to see what happened to the CO₂ in the bedroom while I was asleep. That’s what the big **Aura Room** card on the right is for. It shows the last six hours of CO₂ history and the other readings from that Aura.

You can also use the compact version. I’d put the living room card right next to the control for the air purifier.

**Aura Ring and Aura Room work on your home network without an Aura Link subscription.** The graph uses the history Home Assistant records for the CO₂ sensor.

## Is it a good time to open the window?

See the little weather strip above the rooms? Here’s the full version of **Aura Weather**.

![Full Aura Weather card with a London forecast, outdoor air quality, pollen and the Hub’s advice about opening a window.](assets/aura-weather.png)

*London, 16.8 °C and raining. I could probably have guessed the last part :) The green numbers under the temperatures are the forecast air quality index.*

For this card, the Hub gets the weather and outdoor air quality from [Aura Link](https://link.aura-aq.com/demo). The full view also shows the Hub’s advice on when to air out the room. These outdoor updates need an internet connection and an Aura Link subscription.

## Is that rain coming our way?

The new **Aura Map** card shows you. You see your home on the map and can watch the rain and wind move around it over the next few hours.

![Aura Map with a band of rain and snow crossing England towards London on the left, and a smaller map of air quality on the right.](assets/aura-map.png)

*London, the night of 31 December, from the real forecast. It’s dry now, but the rain gets there around five in the morning.*

You can also look at air quality, smoke, dust and heat. On **Auto** the card picks whatever matters most right now. Zoom out to see the weather coming from farther away. In its settings, you choose the layers, the values at the top, the scale and whether to see 6, 12 or 24 hours ahead.

The map uses the place you chose in Aura Link, and the Hub passes it on to Home Assistant. The forecast covers the whole world, so your home’s position isn’t sent anywhere to get it. The card needs Hub firmware 0.17.0 or later, an internet connection and an Aura Link subscription.

## What if I already use MQTT with my Aura?

If you already have an [Aura AQ running the original firmware](https://github.com/21cncstudio/project_aura), you can keep using its MQTT sensors in Home Assistant today.

If the Aura publishes directly to your MQTT broker, Home Assistant can still receive its readings with the Hub switched off. Aura Room can keep showing those live readings while the Hub is offline.

## Which card should I make next?

Say you have an Aura in the workshop and an extractor fan in Home Assistant. How long does it take for PM2.5 to come back down after you turn on the fan? I’d like to see the times the fan was running right on the graph. The card code is open now, so you can try that yourself without waiting for me to get around to it :)

That’s one idea. [Show me what you’d like to see on your dashboard](https://github.com/21cncstudio/aura_aq_home_assistant/issues/new?template=feature-request.md). A quick sketch or an example from one room is enough. I’d love to see your own cards, fixes and additions too.

If something doesn’t work, you can [report a card issue](https://github.com/21cncstudio/aura_aq_home_assistant/issues/new?template=card-bug.md) or [report an integration issue](https://github.com/21cncstudio/aura_aq_home_assistant/issues/new?template=integration-bug.md).

[Hub story on MakerWorld](https://makerworld.com/en/crowdfunding/467-aura-aq-hub) · [Aura AQ models and build guides](https://aura-aq.com/devices/aura-aq) · [Aura AQ Discord](https://aura-aq.com/discord)

## License

The code is under [GPL-3.0](LICENSE), like the original Aura AQ firmware. You can use it, change it and share it, and shared versions stay open too. One file adapted from Espressif is under [Apache 2.0](LICENSES/Apache-2.0.txt). The Manrope font has [its own license](custom_components/aura_aq/frontend/fonts/OFL.txt). Aura Map uses forecasts from NOAA GFS, contains modified Copernicus Atmosphere Monitoring Service information 2026, and draws its outlines from Natural Earth. The Aura name and logo aren’t part of the code license.
