import pandas as pd


def transform_acs(file_path, year, area_lookup):
    #Read raw CSV from the Census Downloader, preserve GEOID as string
    df = pd.read_csv(file_path, dtype={'GEOID': str})

    #Find all estimate columsn that end in E
    codes = [col for col in df.columns if col.endswith('E') and col != 'NAME']

    #Reshape the DataFrame from wide to long format
    df_long = df.melt(id_vars=["GEOID"], value_vars=codes, var_name="acs_code", value_name="value")

    
    #Map the area_id to df_long
      # 1. Ensure both columns are string type for reliable matching
    df_long['GEOID'] = df_long['GEOID'].astype(str)
    area_lookup = area_lookup.copy()
    area_lookup['geoid'] = area_lookup['geoid'].astype(str)

      # 2. Create a mapping Series from area_lookup
    mapping_dict = area_lookup.set_index('geoid')['area_id']

      # 3. Map the values to a new column in df_long
    df_long['area_id'] = df_long['GEOID'].map(mapping_dict)

    # Add year into the dataframe
    df_long['year'] = year

    # Add error = NULL (until MOEs are available)
    df_long['error'] = None

    # Convert ACS estimates to numeric
    df_long['value'] = pd.to_numeric(
        df_long['value'],
        errors='coerce'
    )

    # Check for unmatched geographies
    if df_long['area_id'].isna().any():
        raise ValueError("Some GEOIDs could not be matched to area_id")

    #Check for duplicated values
    if df_long.duplicated(
    subset=['acs_code', 'area_id', 'year']).any():
        raise ValueError("Duplicate ACS observations detected")

    

    return df_long[['acs_code', 'area_id', 'value', 'error', 'year']]



# Transformation function for acs.indicators table
def transform_indicators(file_path, category_id):
  #Read given codebook
  df = pd.read_csv(file_path)

  #Find the relevant columns(variable_code and label)
  df_relevant = df[['variable_code', 'label']].copy()
  df_relevant.columns = ['acs_code', 'indicator_name']

  #Assign category_id as a column
  df_relevant['category_id'] = category_id

  #Extract table_code from each acs_code (typically the prefix before the underscore)
  df_relevant['table_code'] = df_relevant['acs_code'].str.split('_').str[0]

  #Format DataFrame
  df_relevant = df_relevant[['acs_code', 'category_id', 'indicator_name', 'table_code']]

  #Validate
  if df_relevant.isnull().values.any():
    raise ValueError("Missing values detected")

  if df_relevant.duplicated(subset=['acs_code']).any():
    raise ValueError("Duplicate ACS codes detected")

  if df_relevant['indicator_name'].str.len().max() > 255:
    raise ValueError("Maximum indicator name length exceeded")

  return df_relevant


def transform_geographies(file_path, level_id, city_area_id, tract_lookup=None):

    # Read raw CSV, preserve GEOID as string
    df = pd.read_csv(file_path, dtype={'GEOID': str})

    # Keep geography information
    df = df[['GEOID', 'NAME']].copy()

    # Assign geographic level
    df['level_id'] = level_id

    # Set gateway city flag
    df['is_gateway_city'] = False

    # Determine parent geography
    if level_id == 4:
        df['parent_id'] = city_area_id

    elif level_id == 5:
        if tract_lookup is None:
            raise ValueError("Tract lookup required for block groups")

        # Extract parent tract GEOID
        df['parent_geoid'] = df['GEOID'].str[:11]

        # Map to existing tract area_id
        df['parent_id'] = df['parent_geoid'].map(tract_lookup)

    else:
        raise ValueError("Only tract and block group levels supported")

    # Rename columns to match PostgreSQL
    df = df.rename(columns={
        'GEOID': 'geoid',
        'NAME': 'area_name'
    })

    # Validate
    if df[['geoid', 'area_name', 'parent_id']].isnull().values.any():
        raise ValueError("Missing geographic information or parent IDs")

    if df.duplicated(subset=['geoid']).any():
        raise ValueError("Duplicate GEOIDs detected")

    return df[
        ['area_name', 'level_id', 'parent_id', 'geoid', 'is_gateway_city']
    ]

