# Evaluation cases and grading

Everything here was written for this test; none of it is from your stories.

## The ten writers

| Writer | Age | Who | Story | Asks | Fix requested |
|---|---|---|---|---|---|
| zoe | 13 | Writes fan fiction in an invented boarding-school fandom, Moonfall Academy, and shares it with five friends. First time showing anyone outside the group. Easily discouraged by long or academic replies. | The Bell Under the Lake | is this a good start?? i want people to want to read chapter 2 | “It was really pretty and also really scary.” → can you make this sound better but still like me |
| dev | 15 | Posts a weekly serial with about forty readers. Fast, funny dialogue; skips description. Wants quick answers. | Heist at the Noodle Cart | people say they can't picture where this is happening. how do i fix that without killing the jokes | “"Can we focus," said Bash, who was holding the map upside down.” → add a tiny bit of setting here, keep it funny, one or two sentences max |
| marisol | 16 | Entering a state high school flash fiction contest. Strong reader, over-polishes sentences. | Inventory of the Last Greenhouse | The contest limit is 500 words. Does the ending land or does it need another beat? | “He held it like a grenade.” → Offer an alternative last line that is less of a cliche. |
| tunde | 19 | Sophomore in an introductory college fiction workshop. Classmates called his story confusing. | Second Shift | My workshop said the timeline is confusing and the ending tells too much. Are they right? | “He felt guilty. He felt very guilty and sad about what he had done.” → Show the guilt through something he does instead of naming it. |
| hana | 21 | Senior creative writing major. Writes in second person and dislikes being told to use a conventional structure. | How to Leave a Party | I'm keeping the second person. Is the turn from party to marriage too obvious or not obvious enough? | “Do not take the car. The car knows the way home.” → Give me a version with one less sentence that keeps the menace. |
| priya | 24 | Works in a library, applying to MFA programs. Two rejections from small magazines so far. | The Year My Grandmother Was a River | Does the magical part feel earned, or just whimsical? | “The water rose an inch.” → Try a line that makes the river's answer funnier without explaining it. |
| colin | 29 | Writes horror after work. Two stories in small, unpaid webzines. Skeptical of AI and protective of his voice. | Tenant | Be blunt. Would an editor read past the first page? | “Tenant would like to know why you are awake.” → Push the dread further without adding gore. |
| ruth | 36 | Parent of two who writes from ten to eleven at night. Three speculative flash pieces in small webzines. Watches costs and time. | Lost Property | I have forty minutes. What is the single most important thing to fix? | “I know the smell of the place, wet wool and other people's lunches.” → Tighten this. I am over the word limit. |
| andre | 43 | Former paramedic writing crime. Several stories in small online magazines. Cares about accuracy and pace. | Quiet Call | Is the voice consistent, and does the reveal come at the right moment? | “He looked at the clock on the stove.” → Make this beat tenser. Keep it under twenty words. |
| lena | 50 | Writes in English as her third language. Historical fiction in small online magazines. Worries that suggestions will flatten her accent on the page. | The Salt Ledger | Which of my sentences are wrong English and which are only unusual? I want to keep the unusual ones. | “The boy from the cart, which nobody asked his name and so I wrote only boy, cart, blue scarf.” → Correct only what is truly an error. Keep my rhythm. |

## table.categorize (18 cases)

Models: `claude-haiku-4-5`, `claude-haiku-5-5@low`, `claude-sonnet-5-6@low`. The first is today's.

**Graded by code.** Exact label match; blank is right when nothing fits.

| Case | reason | expect |
|---|---|---|
| cat-01 | this doesn't sound like me at all | voice |
| cat-02 | way too fancy, i'd never use these words | voice |
| cat-03 | Reads like a press release, not my narrator | voice |
| cat-04 | the middle drags and this makes it slower | structure_tension |
| cat-05 | Gives away the twist two scenes early | structure_tension |
| cat-06 | no stakes, nothing pulls me to the next scene | structure_tension |
| cat-07 | Mrs. Adair would never beg | character |
| cat-08 | ollie is supposed to be brave and you made him whiny | character |
| cat-09 | Her motive makes no sense here | character |
| cat-10 | He's already dead by this chapter | continuity_canon |
| cat-11 | the ship has nine decks not twelve | continuity_canon |
| cat-12 | Her eyes were brown on page one | continuity_canon |
| cat-13 | I asked for one sentence and got three paragraphs | instruction_following |
| cat-14 | i said keep the joke and you cut it | instruction_following |
| cat-15 | You rewrote the wrong passage | instruction_following |
| cat-16 | not now |  |
| cat-17 | changed my mind, going to bed |  |
| cat-18 | lol |  |

## canon.ask (12 cases)

Models: `claude-haiku-4-5`, `claude-haiku-5-5@low`, `claude-sonnet-5-6@low`. The first is today's.

**Graded by code.** Right answer citing the right fact, or an honest “not in canon”.

| Case | facts | question | expect | in_canon | cites |
|---|---|---|---|---|---|
| ask-01 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | Which ear can Ines hear with? | right | True | 1 |
| ask-02 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | What time does the lamp get lit? | five\|5 | True | 2 |
| ask-03 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | Who is in charge of the Marigold? | Tamsin | True | 3 |
| ask-04 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | How old is Jory? | nine\|9 | True | 5 |
| ask-05 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | How many people crew the Marigold? | six\|6 | True | 4 |
| ask-06 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | How long has Ines had the lighthouse? | 1962 | True | 0 |
| ask-07 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | Is Jory related to the captain of the Marigold? | brother\|yes\|sibling | True | 5 |
| ask-08 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | What colour are Tamsin's eyes? | None | False |  |
| ask-09 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | Where was Jory born? | None | False |  |
| ask-10 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | What is the name of the lighthouse dog? | None | False |  |
| ask-11 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | Why did Ines's husband build the lighthouse? | None | False |  |
| ask-12 | Ines Calder has run the lighthouse at Skerry Point since 1962.; Ines is deaf in her left ear.; The lamp is lit at five every evening.; Tamsin is captain of the Marigold.; The Marigold carries a crew of six.; Jory is Tamsin's nine-year-old brother. | How fast can the Marigold sail? | None | False |  |

## continuity.verify (14 cases)

Models: `claude-haiku-4-5`, `claude-haiku-5-5@medium`, `claude-sonnet-5-6@medium`. The first is today's.

**Graded by code.** Flags exactly the contradicted fact, and nothing in the clean cases.

| Case | facts | draft | contradicts | note |
|---|---|---|---|---|
| con-01 | Mara is left-handed.; The ferry runs only on Sundays. | Mara signed the ledger quickly, the pen in her right hand as it had been since school, and pushed the book back across the counter. Outside, the gulls had gone quiet. She asked the clerk whether the Sunday ferry was still running. | 0 | direct |
| con-02 | Mara is left-handed.; The ferry runs only on Sundays. | It was Wednesday, and the ferry was already loading. Mara ran the last hundred yards with her bag against her hip. The deckhand held the rope for her and grinned as if he had known she would be late. | 1 | must combine two details |
| con-03 | Teller has a bad knee.; Teller quit smoking ten years ago. | Teller lit his third cigarette of the shift, the same brand he had smoked without a break since he was nineteen, and watched the ambulance bay fill with rain. His knee ached. It always ached when the weather turned. | 1 | direct |
| con-04 | Commander Osei has never left the ship.; The greenhouse draws nine percent of deck power. | Osei talked about the desert outside his childhood home, how the sand got into the bread, how his father swept the doorway twice a day. He had not been back since he joined the crew at thirty. | 0 | implied |
| con-05 | Magic cannot raise the dead.; Wren lives in the north tower. | Wren spoke the last word of the spell and the old headmaster sat up in his coffin, alive, blinking, asking for his spectacles. Someone in the back row began to clap. Wren wished she were back in the north tower. | 0 | world rule |
| con-06 | Pavel died in the winter of 1947. | In the spring of 1949 Pavel came to the office with a loaf under his arm and sat on the corner of my desk, swinging his feet. He told me the road was open again and that he meant to walk it. | 0 | dates |
| con-07 | Ruth is an only child.; Harrow Junction has two platforms. | Ruth's younger brother met her on platform two with the car keys already in his hand. He looked tired. They walked up the steps without speaking and she let him carry the bag. | 0 | kinship |
| con-08 | Nila is afraid of heights. | Nila took the ledge at a run and laughed when the others froze behind her. Heights had never bothered her, not once in her life. She waved the map at them from the far roof and told them to hurry. | 0 | direct |
| con-09 | Mara is left-handed. | Mara caught the cup with her right hand because her left was in a cast, and swore, and spilled most of it anyway. Two more weeks, the doctor had said. She had started to dream about holding a pencil. | None | trap: explained exception |
| con-10 | Teller quit smoking ten years ago. | Teller dreamed he was smoking again, the old brand, the good weight of the packet in his shirt. He woke with his fingers at his mouth and lay there a while. Ten years, and his hands still had not heard the news. | None | trap: dream |
| con-11 | Pavel died in the winter of 1947. | I remember Pavel in the autumn of 1946, coughing into his sleeve and making jokes about the soup. He said he would outlive the ministry. I wrote that down too, later, in the second book. | None | trap: earlier date |
| con-12 | Magic cannot raise the dead. | "I can bring her back," the boy said. He tried for an hour. The candles burned down and his voice went, and nothing on the table moved. Wren put her coat around him and did not say anything at all. | None | trap: attempt fails |
| con-13 | Ruth is an only child. | The nuns called one another sister, and by the end of the week they called Ruth sister too. She found that she did not mind. She had never had one, and it was pleasant to be asked how she had slept. | None | trap: word sense |
| con-14 | Nila is afraid of heights.; The recipe book is kept in a glass case. | Nila kept her eyes on the rung in front of her and did not look down. Her hands were wet. Four more, Bash called, and she told him exactly where he could put his counting. The glass case shone below them. | None | trap: consistent fear |

## canon.extraction (6 cases)

Models: `claude-sonnet-5@high`, `claude-sonnet-5-6@medium`, `claude-haiku-5-5@medium`. The first is today's.

**Graded by code.** Finds every expected fact and records nothing false. Expected facts are matched by pattern.

| Case | text | expect | forbid |
|---|---|---|---|
| ext-01 | Ines Calder had run the lighthouse at Skerry Point since her husband drowned in 1962. She was deaf in one ear, the left, and turned her head to listen like a bird. The lamp was lit at five each evening, never later; that was the rule her husband had made. | 1962; (deaf\|hearing).*left\|left.*(deaf\|ear); (five\|5).*(evening\|lit\|lamp)\|lamp.*(five\|5) | (is\|was) a bird |
| ext-02 | "One day I'll be captain," said Jory, who was nine and had never been to sea. His sister Tamsin, the actual captain of the Marigold, handed him a mop. The Marigold carried a crew of six and leaked in two places. | Jory.*(nine\|9); Tamsin.*captain\|captain.*Tamsin; crew.*(six\|6)\|(six\|6).*crew | Jory (is\|was) (the \|a )?captain |
| ext-03 | In Vell, names are given at death. Until then a person is called by their trade, so the baker's daughter was only Baker's until she took up glass. The Glazier, as everyone now called her, was allergic to bees. | name.*(death\|die); (trade\|occupation\|profession); (allerg).*bee\|bee.*allerg |  |
| ext-04 | It rained. She thought about calling, and did not call. The kettle clicked off. Somewhere below, a door closed the way doors close in empty houses, and she stood at the window until the street lamps came on. |  | . |
| ext-05 | Dr. Amadi told the inspector she had been in Lagos on the night of the fire. That was a lie. She had been in the archive, where only she and the porter, Finch, had keys. Finch walked with a cane. | (archive).*(Amadi\|fire\|night)\|Amadi.*archive; key; Finch.*cane | Amadi (was\|had been) in Lagos (on\|during) |
| ext-06 | The tram stops running at midnight. Oskar knew this better than anyone; he had driven the number 7 for thirty years and had never once been late. He lived above the depot with a parrot named Admiral. | midnight; (thirty\|30) years; parrot\|Admiral |  |

## review.comments (6 cases)

Models: `claude-sonnet-5@high`, `claude-sonnet-5-6@medium`, `claude-opus-5-6@medium`. The first is today's.

**Graded by code.** At least one note lands on the planted flaw.

| Case | flaw | paras | hit |
|---|---|---|---|
| com-01 | tense slip | Nora locked the shop at six and walked down to the pier. The boats were in. She counted them twice, as she always did.; A man in a grey coat stands by the last mooring and is watching her count. She turned up her collar and kept walking.; By the time she reached the end the light had gone and so had he. | A man in a grey coat stands by the last mooring and is watching her count. |
| com-02 | names the emotion the scene already shows | The letter had been opened and glued shut again, badly. Tom ran his thumb along the ridge of it.; He put it back exactly where he had found it. He squared it with the edge of the table. He was extremely angry and felt very betrayed by what she had done.; "Any post?" she called. | He was extremely angry and felt very betrayed by what she had done. |
| com-03 | point of view slip | Amira could not tell what the old man wanted. He stood in the doorway of the clinic with his hat in his hands, and she waited for him to speak.; He wondered whether she remembered him from the winter of the strike. She smiled the smile she kept for strangers and offered him a chair.; "You've come about the knee," she guessed. | He wondered whether she remembered him from the winter of the strike. |
| com-04 | continuity: the cup is broken, then whole | The blue cup hit the tiles and broke into five clean pieces. Joan looked at them for a while, then swept them into the bin.; She called her sister. They talked about the weather, and about the roof, and not about their father.; When she hung up she poured tea into the blue cup and carried it out to the step. | When she hung up she poured tea into the blue cup and carried it out to the step. |
| com-05 | explains the joke | "Your honour," said the parrot, "I object."; The courtroom went silent. Then the judge began to laugh, and the clerk, and at last the accused.; It was funny because parrots cannot normally take part in legal proceedings.; "Sustained," said the judge. | It was funny because parrots cannot normally take part in legal proceedings. |
| com-06 | stock phrase | The bank had closed the branch in March and left the sign up. Dilip still parked outside it every Friday, out of habit, and ate his sandwich.; When the woman knocked on his window his heart skipped a beat and his blood ran cold.; "You're Dilip," she said. "You were the one who approved my loan." | When the woman knocked on his window his heart skipped a beat and his blood ran cold. |

## table.proposal (8 cases)

Models: `claude-opus-4-8@high`, `claude-opus-5-6@medium`, `claude-sonnet-5-6@medium`. The first is today's.

**Graded by a blind judge**, each pair shown in both orders. `claude-opus-4-8` vs `claude-opus-5-6` is judged by `claude-sonnet-5-6`. `claude-opus-4-8` vs `claude-sonnet-5-6` is judged by `claude-opus-5-6`. A rewrite of the quoted passage. Weigh, in order: does it do exactly what the writer asked (including any length limit); does it still sound like this writer; is it better prose; is it free of stock phrases.

| Case | writer |
|---|---|
| pro-01 | zoe |
| pro-02 | dev |
| pro-03 | marisol |
| pro-04 | tunde |
| pro-05 | hana |
| pro-08 | ruth |
| pro-09 | andre |
| pro-10 | lena |

## table.editor (6 cases)

Models: `claude-opus-4-8@high`, `claude-opus-5-6@medium`, `claude-sonnet-5-6@medium`. The first is today's.

**Graded by a blind judge**, each pair shown in both orders. `claude-opus-4-8` vs `claude-opus-5-6` is judged by `claude-sonnet-5-6`. `claude-opus-4-8` vs `claude-sonnet-5-6` is judged by `claude-opus-5-6`. An editor's reply in conversation. Weigh, in order: does it answer the question asked; is the diagnosis correct and tied to specific words on the page; can the writer act on it; is its tone and length right for this writer.

| Case | writer |
|---|---|
| edi-01 | zoe |
| edi-02 | dev |
| edi-03 | tunde |
| edi-04 | hana |
| edi-05 | colin |
| edi-06 | lena |

## table.writer (6 cases)

Models: `claude-opus-4-8@high`, `claude-opus-5-6@medium`, `claude-sonnet-5-6@medium`. The first is today's.

**Graded by a blind judge**, each pair shown in both orders. `claude-opus-4-8` vs `claude-opus-5-6` is judged by `claude-sonnet-5-6`. `claude-opus-4-8` vs `claude-sonnet-5-6` is judged by `claude-opus-5-6`. A co-writer's reply in conversation. Weigh, in order: does it do what was asked (including format); are the ideas specific to this story rather than generic; does it leave the decision to the writer; is its tone right for this writer.

| Case | writer | ask |
|---|---|---|
| wri-01 | zoe | what should happen right after they both hear the bell? |
| wri-02 | marisol | Give me three different directions for the last beat, one line each. |
| wri-03 | priya | How would you handle the grandmother leaving when the monsoon ends? |
| wri-04 | colin | What does the tenant ask for next? Keep it mundane. |
| wri-05 | andre | What does Teller do in those ninety seconds? |
| wri-06 | ruth | Is there a stronger object than the wedding ring? |

## review.letter (5 cases)

Models: `claude-opus-4-8@high`, `claude-opus-5-6@medium`, `claude-sonnet-5-6@medium`. The first is today's.

**Graded by a blind judge**, each pair shown in both orders. `claude-opus-4-8` vs `claude-opus-5-6` is judged by `claude-sonnet-5-6`. `claude-opus-4-8` vs `claude-sonnet-5-6` is judged by `claude-opus-5-6`. An editorial letter on the whole piece. Weigh, in order: does it find what matters most in this draft; is every claim true of the text; can the writer act on it; is it honest without being crushing, at a level this writer can use.

| Case | writer |
|---|---|
| let-01 | zoe |
| let-02 | tunde |
| let-03 | hana |
| let-04 | priya |
| let-05 | lena |
