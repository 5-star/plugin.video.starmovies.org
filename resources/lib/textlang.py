# -*- coding: utf-8 -*-
"""Language of a subtitle file by its most common words: many names do not tell it, and some tell another one."""
import re

WORDS = {
    'por': 'não que uma para com você está isso ele ela mas eu muito foi aqui tem bem quem sim então são nós estou vou seu meu',
    'eng': "the you and that what is it not this have for was are with your know they don't we me he she of to but",
    'spa': 'que no una para con usted está eso él ella pero yo muy fue aquí tiene bien quién sí entonces los las qué lo es el mi',
    'fre': "je vous que est pas les des une pour avec il elle mais très ici c'est nous qui dans ça sur bien et tu ce le",
    'ger': 'ich sie das ist nicht die und der du wir ein eine mit für aber auf es was hier ja mich mir den war',
    'ita': 'che non una per con lei è questo lui ma io molto qui ha bene chi sì allora sono gli della cosa il mi ti',
    'dut': 'ik het een dat niet je van en is wat we zijn maar voor met hij ze hier ja naar mijn die de er'}
WORDS = dict((language, set(words.split())) for language, words in WORDS.items())
SAMPLE = 48 * 1024
MIN_WORDS = 40


def detect(data):
    """'por', 'eng'... from the bytes of a text subtitle, '' when it is not clear."""
    if data[:2] in (b'\xff\xfe', b'\xfe\xff'):
        text = data[:len(data) // 2 * 2].decode('utf-16', 'ignore')
    else:
        try:  # the sample may end in the middle of a letter
            text = data[:-3].decode('utf-8-sig') if len(data) >= SAMPLE else data.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = data.decode('cp1252', 'ignore')
    text = re.sub(r'<[^>]*>|\{[^}]*\}', ' ', text.lower().replace(u'\u2019', "'"))
    words = re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", text)
    if len(words) < MIN_WORDS:
        return ''
    scores = sorted(((sum(1 for w in words if w in known), language) for language, known in WORDS.items()), reverse=True)
    best, second = scores[0], scores[1]
    return best[1] if best[0] >= len(words) * 0.1 and best[0] >= second[0] * 1.8 else ''
