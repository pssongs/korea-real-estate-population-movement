INSERT INTO individual_apt_sales (
    apt_name,
    build_year,
    deal_date,
    floor,
    district_code,
    price_manwon,
    size_m2,
    unit,
    dong
) VALUES (
    :apt_name,
    :build_year,
    :deal_date,
    :floor,
    :district_code,
    :price_manwon,
    :size_m2,
    :unit,
    :dong
) ON CONFLICT (
    apt_name,
    build_year,
    deal_date,
    floor,
    district_code,
    price_manwon,
    size_m2,
    unit,
    dong
)
DO NOTHING;