"""Validated economic specifications; broker permission is always checked separately."""
SPECS = {
    'MGC': {'multiplier':10, 'tick':.1, 'tick_value':1, 'exchange':'COMEX'},
    'MCL': {'multiplier':100, 'tick':.01, 'tick_value':1, 'exchange':'NYMEX'},
    'MES': {'multiplier':5, 'tick':.25, 'tick_value':1.25, 'exchange':'CME'},
    'MNQ': {'multiplier':2, 'tick':.25, 'tick_value':.5, 'exchange':'CME'},
}


def trade_symbol(config):
    return config.get('universe', {}).get('trade', 'MES')


def trade_spec(config):
    return config['instruments'][trade_symbol(config)]


def confirmation_symbol(config):
    return config.get('universe', {}).get('confirmation', 'MNQ')


def feed_symbols(config):
    return list(dict.fromkeys(s for s in (confirmation_symbol(config), trade_symbol(config)) if s))
