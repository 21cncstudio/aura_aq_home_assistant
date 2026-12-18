# Aura AQ for Home Assistant

I wanted to make it as easy as possible for you to connect your [Aura AQ Hub](https://aura-aq.com/products/aura-hub) to Home Assistant.

Say you want to turn off the living room light from the Hub. You’ve already paired it with Home Assistant and told it which room it’s in. Why would I ask you to do that all over again? :)

So I built a wizard to walk you through the connection. You pair the Hub once and pick the devices you want on its screen. The Hub uses your Home Assistant areas, so the light is already in the right room.

**The integration and dashboard cards are still in development.** More cards and features are coming.

I plan to open-source both the integration and the cards here. There’s no public download yet. The Aura Link server code will stay private.

## How do I connect the Hub?

Here’s how it works in the version I’m testing. **The connection is local and doesn’t require an Aura Link subscription.**

1. In Home Assistant, open the **Aura AQ** integration. The wizard can use your existing MQTT broker or help you install Mosquitto on Home Assistant OS if you don’t have a broker yet.
2. The integration looks for your Hub on the local network. You can also enter its local address. The wizard shows you how to set up a separate MQTT login for the Hub.
3. Open **Settings → MQTT → Connect Home Assistant** on the Hub. Enter the eight-digit code in Home Assistant, then approve the broker connection on the Hub’s screen.
4. Choose what you want to see on the Hub and which lights and switches you want to control from its screen. In this preview you can select up to 16 lights, switches, sensors or binary sensors in total.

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

Look at **Aura Ring** on the left. The bedroom and kitchen are both yellow, for different reasons. CO₂ in the bedroom is up to **1,163 ppm**. In the kitchen, CO₂ is only **568 ppm**, but humidity and PM2.5 are up. The ring gives you the same overview you see on the Hub.

I don’t know about you, but in the morning I like to see what happened to the CO₂ in the bedroom while I was asleep. That’s what the big **Aura Room** card on the right is for. It shows the last six hours of CO₂ history and the other readings from that Aura.

You can also use the compact version. I’d put the living room card right next to the control for the air purifier.

**Aura Ring and Aura Room work on your home network without an Aura Link subscription.** The graph uses the history Home Assistant records for the CO₂ sensor.

## Is it a good time to open the window?

See the little weather strip above the rooms? Here’s the full version of **Aura Weather**.

![Full Aura Weather card with a London forecast, outdoor air quality, pollen and the Hub’s advice about opening a window.](assets/aura-weather.png)

*London, 16.8 °C and raining. I could probably have guessed the last part :) The green numbers under the temperatures are the forecast air quality index.*

For this card, the Hub gets the weather and outdoor air quality from [Aura Link](https://link.aura-aq.com/demo). The full view also shows the Hub’s advice on when to air out the room. These outdoor updates need an internet connection and an Aura Link subscription.

## What if I already use MQTT with my Aura?

If you already have an [Aura AQ running the original firmware](https://github.com/21cncstudio/project_aura), you can keep using its MQTT sensors in Home Assistant today.

If the Aura publishes directly to your MQTT broker, Home Assistant can still receive its readings with the Hub switched off. In the version I’m testing, Aura Room can keep showing those live readings while the Hub is offline.

## Which card should I make next?

Say you have an Aura in the workshop and an extractor fan in Home Assistant. How long does it take for PM2.5 to come back down after you turn on the fan? I’d like to see the times the fan was running right on the graph. Once the card code is open, you’ll be able to try that yourself without waiting for me to get around to it :)

That’s one idea. [Show me what you’d like to see on your dashboard](https://github.com/21cncstudio/aura_aq_home_assistant/issues/new?template=feature-request.md). A quick sketch or an example from one room is enough. I’d love to see your own cards, fixes and additions too.

If you’re testing a preview, you can [report a card issue](https://github.com/21cncstudio/aura_aq_home_assistant/issues/new?template=card-bug.md) or [report an integration issue](https://github.com/21cncstudio/aura_aq_home_assistant/issues/new?template=integration-bug.md).

[Hub story on MakerWorld](https://makerworld.com/en/crowdfunding/467-aura-aq-hub) · [Aura AQ models and build guides](https://aura-aq.com/devices/aura-aq) · [Aura AQ Discord](https://aura-aq.com/discord)
