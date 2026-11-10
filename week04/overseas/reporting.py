"""Label legacy native cash fields in their actual overseas settlement currency."""
USD_FIELDS={'gross_pnl_krw','fees_krw','net_pnl_krw','round_trip_cost_krw',
            'target_net_pnl_krw','stop_loss_krw'}


def usd_report(value):
    if isinstance(value,dict):
        return {(key[:-4]+'_usd' if key in USD_FIELDS else key):usd_report(item) for key,item in value.items()}
    if isinstance(value,list):return [usd_report(item) for item in value]
    return value
